"""S2 Watch network messages and members, kept in S2 Watch's own database.

A separate connection to the same file, so the background sync and the window each have
their own (the database is in WAL mode). Messages are kept here in plain text: they are
encrypted only on their way through the server.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class NetMessage:
    message_id: str
    peer: str                  # the conversation: the other station
    direction: str             # "in" or "out"
    sender: str
    recipients: list[str]
    body: dict
    sent_at: datetime
    received_at: datetime | None
    state: str                 # out: queued, held, sent, delivered, expired, failed; in: received, unreadable
    error: str
    read: bool

    @property
    def text(self) -> str:
        return str(self.body.get("text", ""))


@dataclass
class Conversation:
    peer: str
    last_at: datetime
    last_text: str
    unread: int


@dataclass
class Contact:
    call: str
    name: str
    sign_key: str
    box_key: str
    admin: bool
    key_changed_at: datetime | None
    held: bool = False         # their keys changed and the change isn't confirmed: nothing is sent to them


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class NetworkStore:
    def __init__(self, path: str | Path) -> None:
        self.connection = sqlite3.connect(path, timeout=10)
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS net_messages (
                id TEXT PRIMARY KEY,
                peer TEXT NOT NULL,
                direction TEXT NOT NULL,
                sender TEXT NOT NULL,
                recipients TEXT NOT NULL,
                body TEXT NOT NULL,
                sent_at TEXT NOT NULL,
                received_at TEXT,
                state TEXT NOT NULL,
                error TEXT NOT NULL DEFAULT '',
                read INTEGER NOT NULL DEFAULT 0
            )"""
        )
        self.connection.execute("CREATE INDEX IF NOT EXISTS net_messages_peer ON net_messages(peer, sent_at)")
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS net_contacts (
                call TEXT PRIMARY KEY,
                name TEXT NOT NULL DEFAULT '',
                sign_key TEXT NOT NULL,
                box_key TEXT NOT NULL,
                admin INTEGER NOT NULL DEFAULT 0,
                member INTEGER NOT NULL DEFAULT 1,
                first_seen TEXT NOT NULL,
                key_changed_at TEXT
            )"""
        )
        columns = {row[1] for row in self.connection.execute("PRAGMA table_info(net_contacts)")}
        if "held" not in columns:
            self.connection.execute("ALTER TABLE net_contacts ADD COLUMN held INTEGER NOT NULL DEFAULT 0")
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    # -- messages ------------------------------------------------------------------------

    def _message(self, row) -> NetMessage:
        return NetMessage(row[0], row[1], row[2], row[3], json.loads(row[4]), json.loads(row[5]),
                          datetime.fromisoformat(row[6]), _time(row[7]), row[8], row[9], bool(row[10]))

    _COLUMNS = "id, peer, direction, sender, recipients, body, sent_at, received_at, state, error, read"

    def add_outgoing(self, message_id: str, sender: str, recipient: str, body: dict,
                     sent_at: datetime | None = None) -> None:
        self.connection.execute(
            f"INSERT INTO net_messages ({self._COLUMNS}) VALUES (?, ?, 'out', ?, ?, ?, ?, NULL, 'queued', '', 1)",
            (message_id, recipient, sender, json.dumps([recipient]), json.dumps(body),
             (sent_at or datetime.now(timezone.utc)).isoformat()))
        self.connection.commit()

    def add_incoming(self, message_id: str, sender: str, recipients: list[str], body: dict, sent_at: datetime,
                     state: str = "received", error: str = "") -> bool:
        """Keep a received message; False if it was already here (collected twice)."""
        cursor = self.connection.execute(
            f"INSERT OR IGNORE INTO net_messages ({self._COLUMNS}) VALUES (?, ?, 'in', ?, ?, ?, ?, ?, ?, ?, 0)",
            (message_id, sender, sender, json.dumps(recipients), json.dumps(body), sent_at.isoformat(), _now(),
             state, error))
        self.connection.commit()
        return cursor.rowcount > 0

    def queued(self) -> list[NetMessage]:
        rows = self.connection.execute(
            f"SELECT {self._COLUMNS} FROM net_messages WHERE direction = 'out' AND state = 'queued' ORDER BY sent_at"
        ).fetchall()
        return [self._message(row) for row in rows]

    def awaiting_delivery(self, limit: int = 90) -> list[NetMessage]:
        rows = self.connection.execute(
            f"SELECT {self._COLUMNS} FROM net_messages WHERE direction = 'out' AND state = 'sent' "
            "ORDER BY sent_at LIMIT ?", (limit,)).fetchall()
        return [self._message(row) for row in rows]

    def set_state(self, message_id: str, state: str, error: str = "") -> None:
        self.connection.execute("UPDATE net_messages SET state = ?, error = ? WHERE id = ?", (state, error, message_id))
        self.connection.commit()

    def hold(self, message_id: str, error: str) -> None:
        self.set_state(message_id, "held", error)

    def retry(self, message_id: str) -> None:
        self.connection.execute("UPDATE net_messages SET state = 'queued', error = '' WHERE id = ? AND "
                                "direction = 'out' AND state = 'failed'", (message_id,))
        self.connection.commit()

    def message(self, message_id: str) -> NetMessage | None:
        row = self.connection.execute(f"SELECT {self._COLUMNS} FROM net_messages WHERE id = ?",
                                      (message_id,)).fetchone()
        return self._message(row) if row else None

    def thread(self, peer: str) -> list[NetMessage]:
        rows = self.connection.execute(
            f"SELECT {self._COLUMNS} FROM net_messages WHERE peer = ? ORDER BY sent_at, rowid", (peer,)).fetchall()
        return [self._message(row) for row in rows]

    def conversations(self) -> list[Conversation]:
        rows = self.connection.execute(
            """SELECT peer, MAX(sent_at), SUM(CASE WHEN direction = 'in' AND read = 0 THEN 1 ELSE 0 END)
               FROM net_messages GROUP BY peer ORDER BY MAX(sent_at) DESC""").fetchall()
        conversations = []
        for peer, last_at, unread in rows:
            last = self.connection.execute(
                "SELECT body FROM net_messages WHERE peer = ? ORDER BY sent_at DESC, rowid DESC LIMIT 1",
                (peer,)).fetchone()
            text = str(json.loads(last[0]).get("text", "")) if last else ""
            conversations.append(Conversation(peer, datetime.fromisoformat(last_at), text, int(unread or 0)))
        return conversations

    def mark_read(self, peer: str) -> int:
        cursor = self.connection.execute(
            "UPDATE net_messages SET read = 1 WHERE peer = ? AND direction = 'in' AND read = 0", (peer,))
        self.connection.commit()
        return cursor.rowcount

    def unread_count(self) -> int:
        return self.connection.execute(
            "SELECT COUNT(*) FROM net_messages WHERE direction = 'in' AND read = 0").fetchone()[0]

    def delete_conversation(self, peer: str) -> None:
        self.connection.execute("DELETE FROM net_messages WHERE peer = ?", (peer,))
        self.connection.commit()

    # -- members -------------------------------------------------------------------------

    def save_contacts(self, members: list[dict]) -> list[str]:
        """Bring the member list up to date; the call signs whose keys changed (a new computer,
        or keys swapped by whoever controls the server). Their messages are held until the
        change is confirmed (``confirm_keys``)."""
        changed = []
        now = _now()
        known = {row[0]: (row[1], row[2]) for row in
                 self.connection.execute("SELECT call, sign_key, box_key FROM net_contacts")}
        current = set()
        for member in members:
            call = str(member["call"]).upper()
            current.add(call)
            keys = (member["sign_key"], member["box_key"])
            if call not in known:
                self.connection.execute(
                    "INSERT INTO net_contacts (call, name, sign_key, box_key, admin, member, first_seen) "
                    "VALUES (?, ?, ?, ?, ?, 1, ?)", (call, member.get("name", ""), *keys, int(bool(member.get("admin"))),
                                                     now))
                continue
            if known[call] != keys:
                changed.append(call)
            self.connection.execute(
                "UPDATE net_contacts SET name = ?, sign_key = ?, box_key = ?, admin = ?, member = 1, "
                "key_changed_at = CASE WHEN sign_key != ? OR box_key != ? THEN ? ELSE key_changed_at END, "
                "held = CASE WHEN sign_key != ? OR box_key != ? THEN 1 ELSE held END "
                "WHERE call = ?", (member.get("name", ""), *keys, int(bool(member.get("admin"))), *keys, now,
                                   *keys, call))
        # No longer members (revoked): kept, so their old messages still show who they were.
        for call in set(known) - current:
            self.connection.execute("UPDATE net_contacts SET member = 0 WHERE call = ?", (call,))
        self.connection.commit()
        return changed

    def confirm_keys(self, call: str) -> int:
        """The new station code was compared with ``call``: their held messages go; how many."""
        self.connection.execute("UPDATE net_contacts SET held = 0 WHERE call = ?", (call.upper(),))
        cursor = self.connection.execute(
            "UPDATE net_messages SET state = 'queued', error = '' WHERE peer = ? AND direction = 'out' "
            "AND state = 'held'", (call.upper(),))
        self.connection.commit()
        return cursor.rowcount

    _CONTACT = "call, name, sign_key, box_key, admin, key_changed_at, held"

    def _contact(self, row) -> Contact:
        return Contact(row[0], row[1], row[2], row[3], bool(row[4]), _time(row[5]), bool(row[6]))

    def contact(self, call: str) -> Contact | None:
        row = self.connection.execute(
            f"SELECT {self._CONTACT} FROM net_contacts WHERE call = ?", (call.upper(),)).fetchone()
        return self._contact(row) if row else None

    def member(self, call: str) -> Contact | None:
        """``call``'s keys, if they are a member now (not revoked)."""
        row = self.connection.execute(
            f"SELECT {self._CONTACT} FROM net_contacts WHERE call = ? AND member = 1", (call.upper(),)).fetchone()
        return self._contact(row) if row else None

    def contacts(self, members_only: bool = True) -> list[Contact]:
        rows = self.connection.execute(
            f"SELECT {self._CONTACT} FROM net_contacts "
            + ("WHERE member = 1 " if members_only else "") + "ORDER BY call").fetchall()
        return [self._contact(row) for row in rows]
