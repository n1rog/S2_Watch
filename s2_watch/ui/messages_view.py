"""The Messages tab: conversations with other S2 Watch users over the S2 Watch network."""

from __future__ import annotations

from html import escape
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QTextBrowser, QVBoxLayout, QWidget,
)

from s2_watch.network.identity import fingerprint
from s2_watch.network.service import MAX_TEXT, NetworkService, NetworkState

STATE_TEXT = {
    "queued": "waiting to send",
    "held": "held",
    "sent": "sent, not collected yet",
    "delivered": "delivered",
    "expired": "not collected within 30 days",
    "failed": "not sent",
}


class MessagesView(QWidget):
    unread_changed = Signal(int)
    settings_requested = Signal()

    def __init__(self, service: NetworkService, format_time: Callable, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.format_time = format_time
        self.peer: str | None = None

        self.conversations = QListWidget()
        self.conversations.currentItemChanged.connect(self._conversation_chosen)
        self.conversations.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.conversations.customContextMenuRequested.connect(self._conversation_menu)
        new_button = QPushButton("New Message…")
        new_button.clicked.connect(self.new_message)
        settings_button = QPushButton("Network…")
        settings_button.setToolTip("Configuration → S2 Watch Network…")
        settings_button.clicked.connect(self.settings_requested)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        buttons = QHBoxLayout()
        buttons.addWidget(new_button)
        buttons.addWidget(settings_button)
        left_layout.addLayout(buttons)
        left_layout.addWidget(self.conversations, 1)

        self.header = QLabel()
        self.header.setWordWrap(True)
        self.header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                            | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.header.linkActivated.connect(self._link_clicked)
        self.thread = QTextBrowser()
        self.thread.setOpenLinks(False)
        self.thread.anchorClicked.connect(self._link_clicked)
        self.compose = QPlainTextEdit()
        self.compose.setPlaceholderText("Write a message (Ctrl+Enter sends)")
        self.compose.setMaximumHeight(110)
        self.compose.textChanged.connect(self._update_send)
        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self.send)
        QShortcut(QKeySequence("Ctrl+Return"), self.compose, self.send)
        QShortcut(QKeySequence("Ctrl+Enter"), self.compose, self.send)
        compose_row = QHBoxLayout()
        compose_row.addWidget(self.compose, 1)
        compose_row.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignBottom)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.header)
        right_layout.addWidget(self.thread, 1)
        right_layout.addLayout(compose_row)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.status)
        layout.addWidget(split, 1)

        service.messages_changed.connect(self.refresh)
        service.state_changed.connect(self.show_state)
        self.show_state(service.state)
        self.refresh()

    # -- state ---------------------------------------------------------------------------

    def show_state(self, state: NetworkState) -> None:
        when = f" Last checked {self.format_time(state.last_ok)}." if state.last_ok and state.connected else ""
        self.status.setText(f"<b>S2 Watch network:</b> {escape(state.describe())}{escape(when)}")
        self._update_send()

    def _update_send(self) -> None:
        self.send_button.setEnabled(bool(self.peer) and bool(self.compose.toPlainText().strip()))

    # -- conversations -------------------------------------------------------------------

    def refresh(self) -> None:
        store = self.service.store
        conversations = store.conversations()
        if self.peer and self.peer not in {c.peer for c in conversations}:
            conversations.insert(0, None)          # a new conversation, nothing in it yet
        self.conversations.blockSignals(True)
        self.conversations.clear()
        for conversation in conversations:
            peer = conversation.peer if conversation else self.peer
            contact = store.contact(peer)
            name = f" ({contact.name})" if contact and contact.name else ""
            if conversation is None:
                text = f"{peer}{name}\n(new)"
            else:
                preview = conversation.last_text.replace("\n", " ")
                text = f"{peer}{name}" + (f"  [{conversation.unread}]" if conversation.unread else "") + \
                    f"\n{preview[:60]}{'…' if len(preview) > 60 else ''}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, peer)
            if conversation and conversation.unread:
                font = QFont(item.font())
                font.setBold(True)
                item.setFont(font)
            self.conversations.addItem(item)
            if peer == self.peer:
                self.conversations.setCurrentItem(item)
        self.conversations.blockSignals(False)
        if self.peer and self.isVisible():
            store.mark_read(self.peer)
        self.show_thread()
        self.unread_changed.emit(store.unread_count())

    def _conversation_chosen(self, item: QListWidgetItem | None, _previous=None) -> None:
        self.open_conversation(item.data(Qt.ItemDataRole.UserRole) if item else None)

    def open_conversation(self, peer: str | None) -> None:
        self.peer = peer
        if peer and self.service.store.mark_read(peer):
            self.refresh()
            return
        self.show_thread()
        self._update_send()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.peer and self.service.store.mark_read(self.peer):
            self.refresh()

    def show_thread(self) -> None:
        if not self.peer:
            self.header.setText("Choose a conversation, or <b>New Message…</b>")
            self.thread.setHtml("")
            return
        store = self.service.store
        contact = store.contact(self.peer)
        lines = [f"<b>{escape(self.peer)}</b>" + (f" — {escape(contact.name)}" if contact and contact.name else "")]
        if contact is None:
            lines.append("Not in the member list yet.")
        else:
            lines.append(f"Station code {escape(fingerprint(contact.sign_key, contact.box_key))}")
            if store.member(self.peer) is None:
                lines.append("<span style='color:#b00'>No longer a member of the network.</span>")
            if contact.held:
                lines.append(
                    f"<span style='color:#b00'><b>Their keys changed "
                    f"{escape(self.format_time(contact.key_changed_at)) if contact.key_changed_at else ''}.</b> "
                    "Nothing is sent to them, and messages from them may not be theirs, until you compare their new "
                    "station code with them by radio or phone.</span> "
                    f"<a href='confirm:{escape(self.peer)}'>Confirm the new code…</a>")
            elif contact.key_changed_at:
                lines.append(f"<i>Their keys changed {escape(self.format_time(contact.key_changed_at))}; you confirmed "
                             "the new station code.</i>")
        self.header.setText(" · ".join(lines))
        blocks = []
        for message in store.thread(self.peer):
            outgoing = message.direction == "out"
            who = "You" if outgoing else escape(message.sender)
            stamp = escape(self.format_time(message.sent_at))
            if message.state == "unreadable":
                body = f"<i style='color:#b00'>This message couldn't be read: {escape(message.error)}</i>"
            else:
                body = escape(message.text).replace("\n", "<br>")
            note = ""
            if outgoing:
                note = STATE_TEXT.get(message.state, message.state)
                if message.state == "failed":
                    note += f": {escape(message.error)} <a href='retry:{escape(message.message_id)}'>Try again</a>"
                elif message.state == "held":
                    note += f": {escape(message.error)}"
                note = f"<br><small style='color:gray'>{note}</small>"
            colour = "#2a6fb0" if outgoing else "#3a8a3a"
            blocks.append(
                f"<table width='100%' cellspacing='0' cellpadding='6' style='margin-bottom:6px'><tr>"
                f"<td width='4' style='background:{colour}'></td><td>"
                f"<small style='color:gray'>{who} · {stamp}</small><br>{body}{note}</td></tr></table>")
        self.thread.setHtml("".join(blocks) or f"<p style='color:gray'>No messages with {escape(self.peer)} yet.</p>")
        self.thread.verticalScrollBar().setValue(self.thread.verticalScrollBar().maximum())

    def _link_clicked(self, url) -> None:
        target = url.toString() if hasattr(url, "toString") else str(url)
        if target.startswith("retry:"):
            self.service.retry(target.removeprefix("retry:"))
        elif target.startswith("confirm:"):
            self.confirm_keys(target.removeprefix("confirm:"))

    def confirm_keys(self, call: str) -> None:
        contact = self.service.store.contact(call)
        if contact is None:
            return
        code = fingerprint(contact.sign_key, contact.box_key)
        answer = QMessageBox.question(
            self, "Confirm new station code",
            f"{call}'s keys changed. That happens when they move to a new computer, but also if someone "
            f"controlling the server swapped them to read {call}'s messages.\n\n"
            f"Ask {call} to read you the station code shown in their S2 Watch (Configuration → S2 Watch "
            f"Network…), by radio or phone. Is it\n\n    {code}\n\n?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.service.confirm_keys(call)

    def _conversation_menu(self, position) -> None:
        item = self.conversations.itemAt(position)
        if item is None:
            return
        peer = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        delete = menu.addAction(f"Delete Conversation with {peer}…")
        if menu.exec(self.conversations.mapToGlobal(position)) is delete:
            answer = QMessageBox.question(self, "Delete conversation",
                                          f"Delete every message with {peer} from this computer?")
            if answer == QMessageBox.StandardButton.Yes:
                self.service.store.delete_conversation(peer)
                if self.peer == peer:
                    self.peer = None
                self.refresh()

    # -- sending -------------------------------------------------------------------------

    def new_message(self) -> None:
        own = self.service.operator_call().strip().upper()
        calls = [contact.call + (f" ({contact.name})" if contact.name else "")
                 for contact in self.service.store.contacts() if contact.call != own]
        if not calls:
            QMessageBox.information(self, "New message", "No other members yet. The member list comes from the "
                                    "network once this computer is approved.")
            return
        choice, ok = QInputDialog.getItem(self, "New message", "To:", calls, 0, False)
        if ok and choice:
            self.peer = choice.split(" ", 1)[0]
            self.refresh()
            self.compose.setFocus()

    def send(self) -> None:
        text = self.compose.toPlainText().strip()
        if not self.peer or not text:
            return
        if len(text) > MAX_TEXT:
            QMessageBox.warning(self, "Message too long", f"A message can be at most {MAX_TEXT} characters.")
            return
        self.service.send_text(self.peer, text)
        self.compose.clear()
