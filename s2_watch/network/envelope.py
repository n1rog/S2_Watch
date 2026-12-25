"""End-to-end encryption of S2 Watch network messages.

A message is encrypted once with a fresh random key; that key is then sealed separately for
each recipient's public key (X25519, HKDF-SHA256, ChaCha20-Poly1305), and the whole envelope
is signed with the sender's Ed25519 key. The server stores and passes on the envelope without
being able to read it, and a recipient knows it came, unaltered, from the sender.
"""

from __future__ import annotations

import json
import os

from s2_watch.network.identity import Identity, decode, encode

VERSION = 1


class EnvelopeError(ValueError):
    """The message couldn't be opened: not for this station, altered, or not from its sender."""


def canonical(data: dict) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _header(envelope: dict) -> dict:
    return {key: envelope[key] for key in ("v", "id", "from", "sent", "to")}


def _wrap_key(shared: bytes, ephemeral: bytes, recipient: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=b"S2WRAP1" + ephemeral + recipient).derive(shared)


def seal(identity: Identity, message_id: str, sent: int, recipients: dict[str, str], payload: dict) -> dict:
    """The envelope for ``payload``; ``recipients``: call sign → public box key."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

    envelope = {"v": VERSION, "id": message_id, "from": identity.call, "sent": int(sent),
                "to": sorted(recipients)}
    content_key, nonce = os.urandom(32), os.urandom(12)
    envelope["nonce"] = encode(nonce)
    envelope["ciphertext"] = encode(ChaCha20Poly1305(content_key).encrypt(
        nonce, canonical(payload), canonical(_header(envelope))))
    keys = {}
    for call, box_key in sorted(recipients.items()):
        recipient = decode(box_key)
        ephemeral = X25519PrivateKey.generate()
        ephemeral_public = ephemeral.public_key().public_bytes_raw()
        wrap = _wrap_key(ephemeral.exchange(X25519PublicKey.from_public_bytes(recipient)), ephemeral_public, recipient)
        # A fresh key for every recipient, so a fixed nonce is safe.
        keys[call] = {"epk": encode(ephemeral_public),
                      "key": encode(ChaCha20Poly1305(wrap).encrypt(bytes(12), content_key, message_id.encode()))}
    envelope["keys"] = keys
    envelope["sig"] = encode(identity.sign(b"S2MSG1\n" + canonical(envelope)))
    return envelope


def verify(envelope: dict, sender_sign_key: str) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        unsigned = {key: value for key, value in envelope.items() if key != "sig"}
        Ed25519PublicKey.from_public_bytes(decode(sender_sign_key)).verify(
            decode(envelope["sig"]), b"S2MSG1\n" + canonical(unsigned))
    except (InvalidSignature, KeyError, ValueError, TypeError):
        return False
    return True


def open_envelope(identity: Identity, envelope: dict, sender_sign_key: str) -> dict:
    """The payload, once the signature is checked against the sender's key and the message
    is opened with this station's key."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

    if not isinstance(envelope, dict) or envelope.get("v") != VERSION:
        raise EnvelopeError("A message in a format this S2 Watch doesn't know; update S2 Watch.")
    if not verify(envelope, sender_sign_key):
        raise EnvelopeError(f"Not signed by {envelope.get('from')}'s key: it may have been altered.")
    entry = (envelope.get("keys") or {}).get(identity.call)
    if identity.call not in envelope.get("to", []) or not entry:
        raise EnvelopeError("This message isn't addressed to this station.")
    try:
        ephemeral_public = decode(entry["epk"])
        own = identity.box_private_key()
        own_public = own.public_key().public_bytes_raw()
        wrap = _wrap_key(own.exchange(X25519PublicKey.from_public_bytes(ephemeral_public)), ephemeral_public, own_public)
        content_key = ChaCha20Poly1305(wrap).decrypt(bytes(12), decode(entry["key"]), str(envelope["id"]).encode())
        plain = ChaCha20Poly1305(content_key).decrypt(decode(envelope["nonce"]), decode(envelope["ciphertext"]),
                                                      canonical(_header(envelope)))
        payload = json.loads(plain.decode("utf-8"))
    except (InvalidTag, KeyError, ValueError, TypeError):
        raise EnvelopeError("This message couldn't be decrypted with this computer's keys.") from None
    if not isinstance(payload, dict):
        raise EnvelopeError("The message is damaged.")
    return payload
