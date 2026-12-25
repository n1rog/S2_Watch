"""This computer's keys for the S2 Watch network.

Two key pairs, made on this computer and never sent anywhere: one signs everything S2 Watch
sends (so nobody can send as this station), one receives encrypted messages. Only their
public halves go to the server. They are kept in a file beside the database, readable by
this user only; Export Keys saves a passphrase-protected copy.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

FILE_NAME = "network_identity.json"


def encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decode(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def fingerprint(sign_key: str, box_key: str) -> str:
    """A station's code: four groups of five digits, easy to read aloud and compare. The
    administrator checks it with the member (by radio or phone) before approving."""
    digest = hashlib.sha256(b"S2FP1" + decode(sign_key) + decode(box_key)).digest()
    number = int.from_bytes(digest[:9], "big")
    groups = []
    for _ in range(4):
        number, group = divmod(number, 100000)
        groups.append(f"{group:05d}")
    return " ".join(groups)


@dataclass
class Identity:
    call: str
    sign_private: bytes
    box_private: bytes
    created: str

    @classmethod
    def create(cls, call: str) -> Identity:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

        return cls(call.strip().upper(), Ed25519PrivateKey.generate().private_bytes_raw(),
                   X25519PrivateKey.generate().private_bytes_raw(), datetime.now(timezone.utc).isoformat())

    # -- keys ---------------------------------------------------------------------------

    def _signer(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        return Ed25519PrivateKey.from_private_bytes(self.sign_private)

    def box_private_key(self):
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

        return X25519PrivateKey.from_private_bytes(self.box_private)

    @property
    def sign_key(self) -> str:
        """The public signing key, as the server and other members know it."""
        return encode(self._signer().public_key().public_bytes_raw())

    @property
    def box_key(self) -> str:
        """The public key messages to this station are encrypted for."""
        return encode(self.box_private_key().public_key().public_bytes_raw())

    @property
    def code(self) -> str:
        return fingerprint(self.sign_key, self.box_key)

    def sign(self, data: bytes) -> bytes:
        return self._signer().sign(data)

    # -- the file -----------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {"version": 1, "call": self.call, "sign_private": encode(self.sign_private),
                "box_private": encode(self.box_private), "created": self.created}

    @classmethod
    def from_dict(cls, data: dict) -> Identity:
        if data.get("version") != 1:
            raise ValueError("Not an S2 Watch network key file.")
        sign_private, box_private = decode(data["sign_private"]), decode(data["box_private"])
        if len(sign_private) != 32 or len(box_private) != 32:
            raise ValueError("The key file is damaged.")
        return cls(str(data["call"]).upper(), sign_private, box_private, str(data.get("created", "")))

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        # Readable by this user only, from the moment it exists.
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle)
        os.replace(temporary, path)

    @classmethod
    def load(cls, path: Path) -> Identity | None:
        path = Path(path)
        if not path.is_file():
            return None
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))

    # -- export and import, protected by a passphrase ------------------------------------

    def export(self, passphrase: str) -> bytes:
        from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

        salt, nonce = os.urandom(16), os.urandom(12)
        key = _passphrase_key(passphrase, salt)
        sealed = ChaCha20Poly1305(key).encrypt(nonce, json.dumps(self.to_dict()).encode(), b"S2KEYS1")
        return json.dumps({"s2_watch_network_keys": 1, "call": self.call, "salt": encode(salt),
                           "nonce": encode(nonce), "sealed": encode(sealed)}, indent=1).encode()

    @classmethod
    def import_file(cls, data: bytes, passphrase: str) -> Identity:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

        try:
            wrapper = json.loads(data.decode("utf-8"))
            if wrapper.get("s2_watch_network_keys") != 1:
                raise ValueError
            key = _passphrase_key(passphrase, decode(wrapper["salt"]))
            opened = ChaCha20Poly1305(key).decrypt(decode(wrapper["nonce"]), decode(wrapper["sealed"]), b"S2KEYS1")
        except InvalidTag:
            raise ValueError("Wrong passphrase.") from None
        except (ValueError, KeyError, UnicodeDecodeError, TypeError):
            raise ValueError("Not an S2 Watch network key file.") from None
        return cls.from_dict(json.loads(opened))


def _passphrase_key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode("utf-8"))
