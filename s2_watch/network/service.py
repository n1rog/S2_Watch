"""Keeps S2 Watch in step with the network server, in the background.

Nothing is sent anywhere while the network is off (Configuration → S2 Watch Network…).
When on, it checks in as often as the server asks (every 2 minutes, less often as the free
plan's daily limits come closer): sends the messages waiting, notes which were collected,
collects new ones, and keeps the member list current.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from s2_watch.network import available
from s2_watch.network.client import NetworkClient, NetworkError
from s2_watch.network.envelope import EnvelopeError, open_envelope, seal
from s2_watch.network.identity import FILE_NAME, Identity
from s2_watch.network.store import NetworkStore

LOG = logging.getLogger(__name__)

MEMBERS_REFRESH_S = 30 * 60
MAX_TEXT = 8000                 # characters in one message
INBOX_ROUNDS = 5                # batches collected per check
INBOX_BATCH = 90                # the server's batch (D1 allows 100 values per query)
EXPIRES_AFTER = timedelta(days=29)


@dataclass
class NetworkState:
    """Where this station stands with the network, for the window to show."""

    phase: str = "off"          # off, unavailable, no_call, no_server, no_keys, call_changed, not_joined,
    #                             pending, approved, refused, revoked, paused, error
    admin: bool = False
    message: str = ""
    poll_seconds: int = 120
    last_ok: datetime | None = None
    key_change: bool = False
    key_change_requested: bool = False   # someone asked to replace this computer's keys

    WARNING = ("Someone has asked the administrator to replace this computer's keys in your call sign. If it "
               "wasn't you (from a new computer), tell the administrator to refuse it.")

    @property
    def connected(self) -> bool:
        return self.phase == "approved"

    def describe(self) -> str:
        return {
            "off": "Off: S2 Watch doesn't contact the network.",
            "unavailable": "The encryption library isn't installed; update S2 Watch to install it.",
            "no_call": "Set your call sign first (Configuration → Sources).",
            "no_server": "Enter the network's server address.",
            "no_keys": "Not joined yet: Request to Join.",
            "call_changed": "Your call sign has changed since this computer joined: Request to Join again.",
            "not_joined": "The server doesn't know this computer: Request to Join.",
            "pending": ("Waiting for the administrator to approve this computer's new keys."
                        if self.key_change else "Request sent: waiting for the administrator to approve it."),
            "approved": "Connected" + (" (administrator)" if self.admin else "") + ".",
            "refused": "The administrator refused the request. It can be made again a day later.",
            "revoked": "The administrator revoked this membership.",
            "paused": "The network is paused by its administrator; messages wait until it resumes.",
            "error": "Can't reach the network",
        }.get(self.phase, self.phase) + (f" {self.message}" if self.message else "") + \
            (f" ⚠ {self.WARNING}" if self.key_change_requested and self.phase == "approved" else "")


@dataclass
class SyncConfig:
    url: str
    identity_path: Path
    database_path: Path
    messaging: bool
    refresh_members: bool


@dataclass
class SyncResult:
    status: dict
    sent: int = 0
    delivered: int = 0
    received: list[tuple[str, str]] = field(default_factory=list)
    changed_keys: list[str] = field(default_factory=list)
    members_refreshed: bool = False
    note: str = ""


# ---------------------------------------------------------------------------- one sync, off the UI thread

def sync(config: SyncConfig) -> SyncResult:
    identity = Identity.load(config.identity_path)
    client = NetworkClient(config.url, identity)
    result = SyncResult(client.status())
    if result.status.get("status") != "approved" or result.status.get("paused") or not config.messaging:
        return result
    store = NetworkStore(config.database_path)
    try:
        if config.refresh_members or not store.contacts():
            _refresh_members(client, store, result)
        _send_queued(client, store, identity, result)
        _check_receipts(client, store, result)
        _collect(client, store, identity, result)
    finally:
        store.close()
    return result


def _refresh_members(client: NetworkClient, store: NetworkStore, result: SyncResult) -> None:
    result.changed_keys += store.save_contacts(client.members())
    result.members_refreshed = True


def _send_queued(client: NetworkClient, store: NetworkStore, identity: Identity, result: SyncResult) -> None:
    for message in store.queued():
        contact = store.member(message.peer)
        if contact is None and not result.members_refreshed:
            _refresh_members(client, store, result)
            contact = store.member(message.peer)
        if contact is None:
            store.set_state(message.message_id, "failed", f"{message.peer} isn't a member of the network.")
            continue
        if contact.held:
            store.hold(message.message_id, f"{message.peer}'s keys changed: compare their new station code "
                                           "with them, then confirm it.")
            continue
        envelope = seal(identity, message.message_id, int(message.sent_at.timestamp()),
                        {message.peer: contact.box_key}, message.body)
        try:
            client.send(message.message_id, [message.peer], envelope)
        except NetworkError as error:
            if error.status == 0 or error.status >= 500 or error.code in ("free_limit", "send_limit", "paused"):
                result.note = str(error)        # it waits, and goes next time
                return
            store.set_state(message.message_id, "failed", str(error))
            continue
        store.set_state(message.message_id, "sent")
        result.sent += 1


def _check_receipts(client: NetworkClient, store: NetworkStore, result: SyncResult) -> None:
    waiting = store.awaiting_delivery()
    if not waiting:
        return
    reply = client.receipts([message.message_id for message in waiting])
    by_id = {message.message_id: message for message in waiting}
    now = datetime.now(timezone.utc)
    for message_id in reply.get("done", []):
        message = by_id.get(message_id)
        if message is None:
            continue
        # Gone from the server: collected, or deleted unread after 30 days.
        expired = now - message.sent_at > EXPIRES_AFTER
        store.set_state(message_id, "expired" if expired else "delivered",
                        "Not collected within 30 days." if expired else "")
        result.delivered += 0 if expired else 1


def _collect(client: NetworkClient, store: NetworkStore, identity: Identity, result: SyncResult) -> None:
    import json

    for _round in range(INBOX_ROUNDS):
        messages = client.inbox().get("messages", [])
        if not messages:
            return
        collected = []
        for item in messages:
            sender = str(item.get("sender", "")).upper()
            sent = datetime.fromtimestamp(int(item.get("created_at") or time.time()), timezone.utc)
            try:
                envelope = json.loads(item["envelope"])
                if str(envelope.get("id", "")) != str(item.get("id")):
                    raise EnvelopeError("The message's id doesn't match the server's: it may have been replayed.")
                if str(envelope.get("from", "")).upper() != sender:
                    raise EnvelopeError(f"The message claims to be from {envelope.get('from')}, not {sender}.")
                sent = datetime.fromtimestamp(int(envelope["sent"]), timezone.utc)
                contact = store.contact(sender)
                try:
                    if contact is None:
                        raise EnvelopeError(f"{sender} isn't in the member list.")
                    payload = open_envelope(identity, envelope, contact.sign_key)
                except EnvelopeError:
                    if result.members_refreshed:
                        raise
                    _refresh_members(client, store, result)      # new keys (a new computer), or a new member
                    contact = store.contact(sender)
                    if contact is None:
                        raise EnvelopeError(f"{sender} isn't a member of the network.") from None
                    payload = open_envelope(identity, envelope, contact.sign_key)
                text = str(payload.get("text", ""))[:MAX_TEXT]
                body = {"kind": str(payload.get("kind", "text")), "text": text}
                if store.add_incoming(str(item["id"]), sender, list(envelope.get("to", [])), body, sent):
                    result.received.append((sender, text))
            except (EnvelopeError, ValueError, KeyError, TypeError) as error:
                if store.add_incoming(str(item.get("id")), sender, [identity.call], {"kind": "text", "text": ""},
                                      sent, state="unreadable", error=str(error)):
                    result.received.append((sender, "(a message that couldn't be read)"))
            collected.append(str(item.get("id")))
        client.acknowledge(collected)
        if len(messages) < INBOX_BATCH:
            return


# ---------------------------------------------------------------------------- the service

class NetworkService(QObject):
    state_changed = Signal(object)          # NetworkState
    messages_changed = Signal()
    arrived = Signal(list)                  # [(sender, text)] newly received
    _on_ui = Signal(object)

    def __init__(self, database_path: str | Path, get_setting: Callable[[str, str], str],
                 set_setting: Callable[[str, str], None], operator_call: Callable[[], str], parent=None) -> None:
        super().__init__(parent)
        self.database_path = Path(database_path)
        self.identity_path = self.database_path.parent / FILE_NAME
        self.get_setting, self.set_setting, self.operator_call = get_setting, set_setting, operator_call
        self.state = NetworkState()
        self._on_ui.connect(lambda function: function())
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.sync_now)
        self._busy = False
        self._again = False
        self._failures = 0
        self._members_at = 0.0
        self._stopped = False
        self._store: NetworkStore | None = None

    # -- settings ------------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self.get_setting("network.enabled", "0") == "1"

    @property
    def messaging(self) -> bool:
        return self.get_setting("network.messaging", "1") == "1"

    @property
    def url(self) -> str:
        return self.get_setting("network.url", "").strip()

    @property
    def store(self) -> NetworkStore:
        """The window's own connection to the messages."""
        if self._store is None:
            self._store = NetworkStore(self.database_path)
        return self._store

    def identity(self) -> Identity | None:
        try:
            return Identity.load(self.identity_path)
        except (ValueError, KeyError, OSError) as error:
            LOG.warning("network keys unreadable: %s", error)
            return None

    # -- running -------------------------------------------------------------------------

    def start(self) -> None:
        self.apply()

    def shutdown(self) -> None:
        self._stopped = True
        self._timer.stop()
        if self._store is not None:
            self._store.close()
            self._store = None

    def apply(self) -> None:
        """The switches or the address changed: start, or stop contacting the network."""
        if not self.enabled:
            self._timer.stop()
            self._set_state(NetworkState("off"))
            return
        self._failures = 0
        self.sync_now(refresh_members=True)

    def _precheck(self) -> NetworkState | None:
        if not available():
            return NetworkState("unavailable")
        call = self.operator_call().strip().upper()
        if not call:
            return NetworkState("no_call")
        if not self.url:
            return NetworkState("no_server")
        identity = self.identity()
        if identity is None:
            return NetworkState("no_keys")
        if identity.call != call:
            return NetworkState("call_changed")
        return None

    def sync_now(self, refresh_members: bool = False) -> None:
        if self._stopped or not self.enabled:
            return
        if self._busy:
            self._again = True
            return
        blocked = self._precheck()
        if blocked is not None:
            self._timer.stop()
            self._set_state(blocked)
            return
        if time.monotonic() - self._members_at > MEMBERS_REFRESH_S:
            refresh_members = True
        config = SyncConfig(self.url, self.identity_path, self.database_path, self.messaging, refresh_members)
        self._busy = True

        def work() -> None:
            try:
                result, error = sync(config), None
            except NetworkError as failure:
                result, error = None, failure
            except Exception as failure:         # never let the background thread die silently
                LOG.exception("network sync failed")
                result, error = None, NetworkError(0, "internal", str(failure))
            self._on_ui.emit(lambda: self._finished(result, error))

        threading.Thread(target=work, daemon=True, name="s2-network").start()

    def _finished(self, result: SyncResult | None, error: NetworkError | None) -> None:
        self._busy = False
        if self._stopped:
            return
        wait = 120
        if error is not None:
            if error.code == "unknown":
                state, wait = NetworkState("not_joined"), 0
            elif error.code == "paused":
                state, wait = NetworkState("paused", last_ok=self.state.last_ok), 600
            else:
                self._failures += 1
                wait = min(600, 60 * 2 ** (self._failures - 1))
                state = NetworkState("error", self.state.admin, f"{error} Trying again in {wait // 60} min.",
                                     last_ok=self.state.last_ok)
        else:
            self._failures = 0
            status = result.status
            phase = status.get("status", "error")
            if phase == "approved" and status.get("paused"):
                phase = "paused"
            poll = int(status.get("poll_seconds") or 120)
            state = NetworkState(phase, bool(status.get("admin")), result.note, poll, datetime.now(timezone.utc),
                                 bool(status.get("key_change")), bool(status.get("key_change_requested")))
            wait = {"approved": poll if self.messaging else 1800, "pending": 300, "paused": 600}.get(phase, 3600)
            if result.members_refreshed:
                self._members_at = time.monotonic()
            if result.sent or result.delivered or result.received or result.members_refreshed:
                self.messages_changed.emit()
            if result.received:
                self.arrived.emit(result.received)
        self._set_state(state)
        if self._again:
            self._again = False
            self.sync_now()
        elif wait and self.enabled:
            self._timer.start(wait * 1000)

    def _set_state(self, state: NetworkState) -> None:
        self.state = state
        self.state_changed.emit(state)

    # -- what the window asks for --------------------------------------------------------

    def send_text(self, peer: str, text: str) -> str:
        """Queue a message to ``peer``; it goes at once if the network is reachable."""
        text = text.strip()[:MAX_TEXT]
        message_id = str(uuid.uuid4())
        self.store.add_outgoing(message_id, self.operator_call().strip().upper(), peer.strip().upper(),
                                {"kind": "text", "text": text})
        self.messages_changed.emit()
        self.sync_now()
        return message_id

    def confirm_keys(self, call: str) -> None:
        """The user compared ``call``'s new station code with them: send what was held."""
        self.store.confirm_keys(call)
        self.messages_changed.emit()
        self.sync_now()

    def retry(self, message_id: str) -> None:
        self.store.retry(message_id)
        self.messages_changed.emit()
        self.sync_now()

    def in_background(self, work: Callable[[], object], done: Callable[[object, Exception | None], None]) -> None:
        """Run ``work`` off the UI thread; ``done(result, error)`` back on it."""
        def run() -> None:
            try:
                result, error = work(), None
            except Exception as failure:     # reported to the caller
                result, error = None, failure
            self._on_ui.emit(lambda: done(result, error))

        threading.Thread(target=run, daemon=True, name="s2-network-request").start()

    def client(self) -> NetworkClient:
        identity = self.identity()
        if identity is None:
            raise NetworkError(0, "no_keys", "This computer hasn't joined the network.")
        return NetworkClient(self.url, identity)

    def request_join(self, name: str, note: str, setup_code: str,
                     done: Callable[[object, Exception | None], None]) -> None:
        """Make this computer's keys if it has none (or they are for another call sign), and
        ask the administrator to approve them."""
        call = self.operator_call().strip().upper()
        url = self.url
        path = self.identity_path

        def work() -> dict:
            identity = Identity.load(path) if path.is_file() else None
            if identity is None or identity.call != call:
                if identity is not None:
                    path.replace(path.with_name(f"{path.stem}.{identity.call}.old.json"))
                identity = Identity.create(call)
                identity.save(path)
            return NetworkClient(url, identity).join(name, note, setup_code)

        def finished(result, error) -> None:
            done(result, error)
            self.sync_now(refresh_members=True)

        self.in_background(work, finished)

    def admin(self, action: Callable[[NetworkClient], object], done: Callable[[object, Exception | None], None]) -> None:
        """An administrator's request (overview, decide, pause)."""
        try:
            client = self.client()
        except NetworkError as error:
            done(None, error)
            return
        self.in_background(lambda: action(client), done)

    def replace_identity(self, identity: Identity) -> None:
        """Keys imported from another computer (or a backup)."""
        current = self.identity()
        if current is not None and self.identity_path.is_file():
            self.identity_path.replace(self.identity_path.with_name(
                f"{self.identity_path.stem}.{current.call}.old.json"))
        identity.save(self.identity_path)
        self.sync_now(refresh_members=True)
