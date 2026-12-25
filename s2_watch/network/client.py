"""Requests to the S2 Watch network server, each signed with this computer's key."""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from s2_watch import __version__
from s2_watch.network.identity import Identity, encode

USER_AGENT = f"S2-Watch/{__version__} (https://github.com/n1rog/S2_Watch)"
TIMEOUT_S = 20


class NetworkError(Exception):
    """The server refused a request (``status`` 4xx/5xx, ``code`` its reason), or couldn't be reached (status 0)."""

    def __init__(self, status: int, code: str, message: str, extra: dict | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.extra = extra or {}


def normalise_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if url and "://" not in url:
        url = "https://" + url
    return url


class NetworkClient:
    def __init__(self, base_url: str, identity: Identity, timeout: float = TIMEOUT_S) -> None:
        self.base_url = normalise_url(base_url)
        self.identity = identity
        self.timeout = timeout

    def request(self, method: str, path: str, data: dict | None = None) -> dict:
        if not self.base_url:
            raise NetworkError(0, "no_server", "No server address is set.")
        url = self.base_url + path
        body = json.dumps(data).encode("utf-8") if data is not None else b""
        stamp = str(int(time.time()))
        parsed = urllib.parse.urlsplit(url)
        signed_path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        text = f"S2NET1\n{method}\n{signed_path}\n{stamp}\n{hashlib.sha256(body).hexdigest()}".encode()
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json", "X-S2-Call": self.identity.call,
                   "X-S2-Time": stamp, "X-S2-Signature": encode(self.identity.sign(text))}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=body if data is not None else None, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as error:
            try:
                reply = json.loads(error.read().decode("utf-8") or "{}")
            except ValueError:
                reply = {}
            raise NetworkError(error.code, str(reply.pop("error", "http")),
                               str(reply.pop("message", f"The server answered {error.code}.")), reply) from None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise NetworkError(0, "unreachable", f"Can't reach the server: {reason}") from None
        except ValueError:
            raise NetworkError(0, "bad_reply", "The server's reply wasn't understood. Is the address right?") from None

    # -- member requests -----------------------------------------------------------------

    def join(self, name: str = "", note: str = "", setup_code: str = "") -> dict:
        data = {"call": self.identity.call, "name": name, "note": note, "sign_key": self.identity.sign_key,
                "box_key": self.identity.box_key}
        if setup_code:
            data["setup_code"] = setup_code
        return self.request("POST", "/v1/join", data)

    def status(self) -> dict:
        return self.request("GET", "/v1/status")

    def members(self) -> list[dict]:
        return self.request("GET", "/v1/members").get("members", [])

    def send(self, message_id: str, recipients: list[str], envelope: dict) -> dict:
        return self.request("POST", "/v1/messages", {"id": message_id, "recipients": recipients,
                                                     "envelope": json.dumps(envelope)})

    def inbox(self) -> dict:
        return self.request("GET", "/v1/inbox")

    def acknowledge(self, ids: list[str]) -> dict:
        return self.request("POST", "/v1/ack", {"ids": ids})

    def receipts(self, ids: list[str]) -> dict:
        return self.request("POST", "/v1/receipts", {"ids": ids})

    # -- the administrator ---------------------------------------------------------------

    def overview(self) -> dict:
        return self.request("GET", "/v1/admin/overview")

    def decide(self, call: str, action: str, sign_key: str = "") -> dict:
        """``sign_key``: for approving, the keys the administrator compared (the server refuses
        if the request has changed since)."""
        data = {"call": call, "action": action}
        if sign_key:
            data["sign_key"] = sign_key
        return self.request("POST", "/v1/admin/decide", data)

    def refuse_many(self, calls: list[str]) -> dict:
        return self.request("POST", "/v1/admin/refuse-many", {"calls": calls})

    def pause(self, paused: bool) -> dict:
        return self.request("POST", "/v1/admin/pause", {"paused": paused})
