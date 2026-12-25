"""The S2 Watch network (0.67.0): keys, end-to-end encryption, and the server.

The server tests run the real worker code (server/src/worker.js) under Node with SQLite in
place of Cloudflare's D1; they are skipped where Node 22.13+ isn't installed (set S2_NODE to
its path)."""

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from s2_watch.network.client import NetworkClient, NetworkError
from s2_watch.network.envelope import EnvelopeError, open_envelope, seal, verify
from s2_watch.network.identity import Identity, fingerprint
from s2_watch.network.service import SyncConfig, sync
from s2_watch.network.store import NetworkStore

SERVER = Path(__file__).resolve().parent.parent / "server"
_URLOPEN = urllib.request.urlopen      # before the suite's no_network guard replaces it


# ---------------------------------------------------------------------------- keys and envelopes

def test_keys_survive_the_file_and_a_passphrase_export(tmp_path: Path) -> None:
    identity = Identity.create("n1rog")
    assert identity.call == "N1ROG"
    path = tmp_path / "keys.json"
    identity.save(path)
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600         # readable by this user only
    assert Identity.load(path).sign_key == identity.sign_key
    exported = identity.export("correct horse")
    assert identity.to_dict()["sign_private"] not in exported.decode()
    assert Identity.import_file(exported, "correct horse").box_key == identity.box_key
    with pytest.raises(ValueError, match="Wrong passphrase"):
        Identity.import_file(exported, "wrong")
    code = identity.code
    assert len(code.split()) == 4 and all(len(group) == 5 and group.isdigit() for group in code.split())
    assert code == fingerprint(identity.sign_key, identity.box_key)


def test_only_the_recipient_can_open_a_message_and_tampering_shows() -> None:
    sender, recipient, stranger = Identity.create("N1ROG"), Identity.create("K7ABC"), Identity.create("W1XYZ")
    envelope = seal(sender, "message-0001", 1766700000, {"K7ABC": recipient.box_key},
                    {"kind": "text", "text": "Net at 2100Z on 7.078"})
    assert "Net at" not in json.dumps(envelope)              # the server sees only ciphertext
    assert open_envelope(recipient, envelope, sender.sign_key)["text"] == "Net at 2100Z on 7.078"
    with pytest.raises(EnvelopeError, match="isn't addressed"):
        open_envelope(stranger, envelope, sender.sign_key)
    with pytest.raises(EnvelopeError, match="Not signed"):
        open_envelope(recipient, envelope, stranger.sign_key)  # someone else's key: not from N1ROG
    altered = dict(envelope, to=["K7ABC", "W1XYZ"])
    assert not verify(altered, sender.sign_key)
    forged = dict(envelope, ciphertext=envelope["ciphertext"][:-4] + "AAAA")
    with pytest.raises(EnvelopeError):
        open_envelope(recipient, forged, sender.sign_key)


# ---------------------------------------------------------------------------- the server

def _node() -> str | None:
    node = os.environ.get("S2_NODE") or shutil.which("node")
    if not node:
        return None
    try:
        version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout
    except OSError:
        return None
    major, minor = (int(part) for part in version.strip().lstrip("v").split(".")[:2])
    return node if (major, minor) >= (22, 13) else None


@pytest.fixture
def server(tmp_path: Path, monkeypatch):
    def local_only(request, *args, **kwargs):
        url = request.full_url if isinstance(request, urllib.request.Request) else request
        if not url.startswith("http://127.0.0.1:"):
            raise urllib.error.URLError("network disabled in tests")
        return _URLOPEN(request, *args, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", local_only)
    node = _node()
    if node is None:
        pytest.skip("Node 22.13+ isn't installed")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen([node, "--no-warnings", str(SERVER / "dev" / "dev_server.mjs"), str(port),
                                str(tmp_path / "server.db")],
                               env={**os.environ, "SETUP_CODE": "first-admin"}, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/v1/health", timeout=1).read()
            break
        except OSError:
            time.sleep(0.05)
    else:
        process.kill()
        pytest.fail(process.stdout.read().decode())
    yield url
    process.terminate()
    process.wait(5)


def test_joining_is_approved_by_the_administrator(server: str) -> None:
    admin = NetworkClient(server, Identity.create("N1ROG"))
    with pytest.raises(NetworkError, match="setup code is wrong"):
        admin.join(setup_code="guess")
    assert admin.join("Admin", setup_code="first-admin") == {"status": "approved", "admin": True}
    assert admin.status()["admin"] is True
    member = NetworkClient(server, Identity.create("K7ABC"))
    assert member.join("Al", "MR08 net control")["status"] == "pending"
    with pytest.raises(NetworkError) as refused:
        member.members()
    assert refused.value.status == 403
    # A second administrator can't claim the network with the setup code.
    with pytest.raises(NetworkError, match="already has its administrator"):
        NetworkClient(server, Identity.create("W1XYZ")).join(setup_code="first-admin")
    request = admin.overview()["requests"][0]
    assert request["call"] == "K7ABC" and request["note"] == "MR08 net control"
    assert fingerprint(request["sign_key"], request["box_key"]) == member.identity.code   # compared aloud
    admin.decide("K7ABC", "approve", request["sign_key"])
    assert member.status()["status"] == "approved"
    with pytest.raises(NetworkError, match="Only the network's administrator"):
        member.overview()
    assert [row["call"] for row in member.members()] == ["K7ABC", "N1ROG"]
    # Someone else claiming K7ABC with their own keys only makes a request; the member keeps working.
    impostor = NetworkClient(server, Identity.create("K7ABC"))
    assert impostor.join()["key_change"] is True
    assert member.status()["status"] == "approved"
    assert member.status()["key_change_requested"] is True          # the real member is told
    admin.decide("K7ABC", "refuse")
    with pytest.raises(NetworkError) as unknown:
        impostor.status()
    assert unknown.value.code == "unknown"
    admin.decide("K7ABC", "revoke")
    assert member.status()["status"] == "revoked"
    with pytest.raises(NetworkError, match="revoked"):
        member.join()


def test_signatures_and_the_clock_are_checked(server: str) -> None:
    client = NetworkClient(server, Identity.create("N1ROG"))
    client.join(setup_code="first-admin")
    # Signed with another key under the same call sign.
    with pytest.raises(NetworkError) as wrong:
        NetworkClient(server, Identity.create("N1ROG")).members()
    assert wrong.value.status == 401
    request = urllib.request.Request(server + "/v1/members", headers={
        "X-S2-Call": "N1ROG", "X-S2-Time": str(int(time.time()) - 3600), "X-S2-Signature": "AAAA"})
    with pytest.raises(urllib.error.HTTPError) as stale:
        urllib.request.urlopen(request)
    assert json.loads(stale.value.read())["error"] == "clock"


def _approved_pair(server: str):
    admin = NetworkClient(server, Identity.create("N1ROG"))
    admin.join(setup_code="first-admin")
    member = NetworkClient(server, Identity.create("K7ABC"))
    member.join()
    admin.decide("K7ABC", "approve", member.identity.sign_key)
    return admin, member


def test_a_message_goes_end_to_end_and_is_deleted_once_collected(server: str, tmp_path: Path) -> None:
    admin, member = _approved_pair(server)
    paths = {}
    for client in (admin, member):
        folder = tmp_path / client.identity.call
        folder.mkdir()
        client.identity.save(folder / "keys.json")
        paths[client.identity.call] = folder

    def run(call: str) -> object:
        folder = paths[call]
        return sync(SyncConfig(server, folder / "keys.json", folder / "s2.db", True, False))

    sender = NetworkStore(paths["K7ABC"] / "s2.db")
    sender.add_outgoing("11111111-aaaa", "K7ABC", "N1ROG", {"kind": "text", "text": "QRV on 3.588?"})
    sender.add_outgoing("22222222-bbbb", "K7ABC", "W0NOT", {"kind": "text", "text": "to nobody"})
    result = run("K7ABC")
    assert result.sent == 1
    assert sender.message("11111111-aaaa").state == "sent"
    assert sender.message("22222222-bbbb").state == "failed"
    assert "isn't a member" in sender.message("22222222-bbbb").error
    received = run("N1ROG")
    assert received.received == [("K7ABC", "QRV on 3.588?")]
    inbox = NetworkStore(paths["N1ROG"] / "s2.db")
    assert inbox.unread_count() == 1
    assert [(c.peer, c.last_text, c.unread) for c in inbox.conversations()] == [("K7ABC", "QRV on 3.588?", 1)]
    assert run("N1ROG").received == []                       # collected once
    assert admin.overview()["waiting_deliveries"] == 0       # and gone from the server
    assert run("K7ABC").delivered == 1
    assert sender.message("11111111-aaaa").state == "delivered"
    sender.close()
    inbox.close()


def test_a_paused_network_keeps_messages_waiting(server: str, tmp_path: Path) -> None:
    admin, member = _approved_pair(server)
    admin.pause(True)
    assert member.status()["paused"] is True
    with pytest.raises(NetworkError) as paused:
        member.inbox()
    assert paused.value.code == "paused"
    assert admin.overview()["paused"] is True                # the administrator still works
    member.identity.save(tmp_path / "keys.json")
    store = NetworkStore(tmp_path / "s2.db")
    store.add_outgoing("33333333-cccc", "K7ABC", "N1ROG", {"kind": "text", "text": "waiting"})
    sync(SyncConfig(server, tmp_path / "keys.json", tmp_path / "s2.db", True, False))
    assert store.message("33333333-cccc").state == "queued"
    admin.pause(False)
    assert sync(SyncConfig(server, tmp_path / "keys.json", tmp_path / "s2.db", True, False)).sent == 1
    store.close()


def test_the_free_plan_is_protected(server: str) -> None:
    admin, member = _approved_pair(server)
    usage = admin.overview()["usage"]
    assert usage["free_requests"] == 100000 and usage["poll_seconds"] == 120
    with pytest.raises(NetworkError) as large:
        member.send("44444444-dddd", ["N1ROG"], {"padding": "x" * 70000})
    assert large.value.code == "too_large"


def _wait(condition, seconds: float = 10) -> None:
    from PySide6.QtWidgets import QApplication

    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        QApplication.processEvents()
        time.sleep(0.02)


def test_the_service_joins_sends_and_reports_its_state(server: str, tmp_path: Path) -> None:
    from s2_watch.network.service import NetworkService

    services = {}
    for call in ("N1ROG", "K7ABC"):
        folder = tmp_path / call
        folder.mkdir()
        settings = {"network.enabled": "1", "network.url": server, "operator.callsign": call}
        services[call] = NetworkService(folder / "s2.db", lambda key, default="", s=settings: s.get(key, default),
                                        lambda key, value, s=settings: s.__setitem__(key, value),
                                        lambda s=settings: s["operator.callsign"])
    admin, member = services["N1ROG"], services["K7ABC"]
    admin.start()
    _wait(lambda: admin.state.phase == "no_keys")            # nothing sent before joining
    replies = []
    admin.request_join("", "", "first-admin", lambda result, error: replies.append((result, error)))
    _wait(lambda: admin.state.phase == "approved")
    assert replies == [({"status": "approved", "admin": True}, None)] and admin.state.admin
    member.request_join("Al", "", "", lambda result, error: None)
    _wait(lambda: member.state.phase == "pending")
    decided = []
    admin.admin(lambda client: client.decide("K7ABC", "approve", member.identity().sign_key), lambda result, error: decided.append(error))
    _wait(lambda: decided == [None])
    member.sync_now(refresh_members=True)
    _wait(lambda: member.state.phase == "approved" and member.store.member("N1ROG") is not None)
    arrived = []
    admin.arrived.connect(arrived.extend)
    member.send_text("N1ROG", "Hello from K7ABC")
    _wait(lambda: member.store.thread("N1ROG")[-1].state == "sent")
    admin.sync_now(refresh_members=True)
    _wait(lambda: arrived == [("K7ABC", "Hello from K7ABC")])
    member.sync_now()
    _wait(lambda: member.store.thread("N1ROG")[-1].state == "delivered")
    for service in services.values():
        service.shutdown()


class _From:
    """Requests sent as if from another internet address (Cloudflare's CF-Connecting-IP)."""

    def __init__(self, monkeypatch) -> None:
        self.address = ""
        inner = urllib.request.urlopen

        def urlopen(request, *args, **kwargs):
            if self.address and isinstance(request, urllib.request.Request):
                request.add_header("CF-Connecting-IP", self.address)
            return inner(request, *args, **kwargs)

        monkeypatch.setattr(urllib.request, "urlopen", urlopen)


def test_only_the_keys_the_administrator_compared_are_approved(server: str) -> None:
    admin = NetworkClient(server, Identity.create("N1ROG"))
    admin.join(setup_code="first-admin")
    member = NetworkClient(server, Identity.create("K7ABC"))
    member.join()
    compared = admin.overview()["requests"][0]["sign_key"]       # read aloud: matches the member's code
    impostor = NetworkClient(server, Identity.create("K7ABC"))
    impostor.join()                                              # asks again, in the meantime
    with pytest.raises(NetworkError) as changed:
        admin.decide("K7ABC", "approve", compared)
    assert changed.value.code == "changed"
    with pytest.raises(NetworkError):
        admin.decide("K7ABC", "approve")                         # without the keys: refused too
    with pytest.raises(NetworkError):
        impostor.members()
    # The same for a member's new computer.
    member.join()
    admin.decide("K7ABC", "approve", member.identity.sign_key)
    NetworkClient(server, Identity.create("K7ABC")).join()       # someone asks for new keys in K7ABC's name
    with pytest.raises(NetworkError) as stale:
        admin.decide("K7ABC", "approve", member.identity.sign_key)
    assert stale.value.code == "changed"
    assert member.status()["status"] == "approved"


def test_one_address_can_t_fill_the_waiting_list(server: str, monkeypatch) -> None:
    sender = _From(monkeypatch)
    admin = NetworkClient(server, Identity.create("N1ROG"))
    admin.join(setup_code="first-admin")
    sender.address = "203.0.113.7"
    for call in ("W1AAA", "W1AAB", "W1AAC"):
        NetworkClient(server, Identity.create(call)).join()
    with pytest.raises(NetworkError) as busy:
        NetworkClient(server, Identity.create("W1AAD")).join()
    assert busy.value.code == "busy"
    sender.address = "2001:db8:1:2:aaaa::1"                    # IPv6 counts by its /64
    for call in ("W2AAA", "W2AAB", "W2AAC"):
        NetworkClient(server, Identity.create(call)).join()
    sender.address = "2001:db8:1:2:bbbb::9"
    with pytest.raises(NetworkError):
        NetworkClient(server, Identity.create("W2AAD")).join()
    sender.address = "198.51.100.20"                             # a real member elsewhere still gets in
    assert NetworkClient(server, Identity.create("K7ABC")).join()["status"] == "pending"
    # The administrator clears the flood in one go; the address may ask again.
    waiting = [request["call"] for request in admin.overview()["requests"]]
    flood = [call for call in waiting if call != "K7ABC"]
    assert admin.refuse_many(flood)["refused"] == 6
    assert [request["call"] for request in admin.overview()["requests"]] == ["K7ABC"]
    sender.address = "203.0.113.7"
    assert NetworkClient(server, Identity.create("W1AAD")).join()["status"] == "pending"


def test_a_contact_s_new_keys_hold_messages_until_confirmed(server: str, tmp_path: Path) -> None:
    admin, member = _approved_pair(server)
    admin.identity.save(tmp_path / "keys.json")
    config = SyncConfig(server, tmp_path / "keys.json", tmp_path / "s2.db", True, True)
    sync(config)
    store = NetworkStore(tmp_path / "s2.db")
    assert not store.contact("K7ABC").held                     # first seen: approved by the administrator
    # K7ABC's keys change on the server (a new computer, or someone swapping them).
    moved = NetworkClient(server, Identity.create("K7ABC"))
    moved.join()
    admin.decide("K7ABC", "approve", moved.identity.sign_key)
    store.add_outgoing("66666666-ffff", "N1ROG", "K7ABC", {"kind": "text", "text": "for K7ABC only"})
    sync(config)
    assert store.contact("K7ABC").held
    message = store.message("66666666-ffff")
    assert message.state == "held" and "station code" in message.error
    assert store.confirm_keys("K7ABC") == 1                    # compared by radio
    assert sync(config).sent == 1
    store.close()


def test_a_message_resent_under_another_id_isn_t_accepted(server: str, tmp_path: Path) -> None:
    admin, member = _approved_pair(server)
    envelope = seal(member.identity, "77777777-aaaa", int(time.time()), {"N1ROG": admin.identity.box_key},
                    {"kind": "text", "text": "once"})
    member.send("77777777-aaaa", ["N1ROG"], envelope)
    member.send("88888888-bbbb", ["N1ROG"], envelope)            # the same message again, as a new one
    admin.identity.save(tmp_path / "keys.json")
    result = sync(SyncConfig(server, tmp_path / "keys.json", tmp_path / "s2.db", True, True))
    store = NetworkStore(tmp_path / "s2.db")
    assert store.message("77777777-aaaa").state == "received"
    assert store.message("88888888-bbbb").state == "unreadable"
    assert len([text for _sender, text in result.received if text == "once"]) == 1
    store.close()
