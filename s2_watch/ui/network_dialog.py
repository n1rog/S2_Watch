"""Configuration → S2 Watch Network…: the switches, joining, keys, and the administrator's window."""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from s2_watch.network.client import normalise_url
from s2_watch.network.identity import Identity, fingerprint
from s2_watch.network.service import NetworkService, NetworkState


class NetworkDialog(QDialog):
    def __init__(self, service: NetworkService, format_time: Callable, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("S2 Watch Network")
        self.service = service
        self.format_time = format_time
        self._admin_window: AdminDialog | None = None
        intro = QLabel(
            "S2 Watch's own network, for messages between S2 Watch users. Messages are encrypted on this computer "
            "for their recipients: the server and its administrator can't read them. The administrator approves "
            "each member. <a href='help:network'>Help</a>")
        intro.setWordWrap(True)
        intro.setOpenExternalLinks(False)
        intro.linkActivated.connect(lambda _link: self._open_help())
        self.enabled = QCheckBox("Connect to the S2 Watch network")
        self.enabled.setToolTip("Off: S2 Watch never contacts the network.")
        self.enabled.setChecked(service.enabled)
        self.enabled.toggled.connect(self._switches_changed)
        self.messaging = QCheckBox("Messages (the Messages tab)")
        self.messaging.setChecked(service.messaging)
        self.messaging.toggled.connect(self._switches_changed)
        self.url = QLineEdit(service.url)
        self.url.setPlaceholderText("https://s2-watch-network.example.workers.dev (from the administrator)")
        self.url.editingFinished.connect(self._url_changed)
        self.call = QLabel()
        self.code = QLabel()
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.code.setToolTip("Read this to the administrator so they know the request is yours.")
        self.status = QLabel()
        self.status.setWordWrap(True)

        form = QFormLayout()
        form.addRow(self.enabled)
        form.addRow("", self.messaging)
        form.addRow("Server address:", self.url)
        form.addRow("Call sign:", self.call)
        form.addRow("Station code:", self.code)
        form.addRow("Status:", self.status)

        self.join_button = QPushButton("Request to Join…")
        self.join_button.clicked.connect(self.request_join)
        self.check_button = QPushButton("Check Now")
        self.check_button.clicked.connect(lambda: self.service.sync_now(refresh_members=True))
        self.export_button = QPushButton("Export Keys…")
        self.export_button.setToolTip("A passphrase-protected copy of this computer's keys, for a backup or a "
                                      "new computer")
        self.export_button.clicked.connect(self.export_keys)
        import_button = QPushButton("Import Keys…")
        import_button.clicked.connect(self.import_keys)
        self.admin_button = QPushButton("Administer Network…")
        self.admin_button.clicked.connect(self.open_admin)
        buttons = QHBoxLayout()
        for button in (self.join_button, self.check_button, self.export_button, import_button, self.admin_button):
            buttons.addWidget(button)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.close)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(close)
        self.resize(720, 360)
        service.state_changed.connect(self.show_state)
        self.show_state(service.state)

    def _open_help(self) -> None:
        parent = self.parent()
        if parent is not None and hasattr(parent, "show_help"):
            parent.show_help("network")

    def _switches_changed(self) -> None:
        self.service.set_setting("network.enabled", "1" if self.enabled.isChecked() else "0")
        self.service.set_setting("network.messaging", "1" if self.messaging.isChecked() else "0")
        self.service.apply()

    def _url_changed(self) -> None:
        url = normalise_url(self.url.text())
        self.url.setText(url)
        if url != self.service.url:
            self.service.set_setting("network.url", url)
            self.service.apply()

    def show_state(self, state: NetworkState) -> None:
        call = self.service.operator_call().strip().upper()
        self.call.setText(escape(call) if call else "<i>not set: Configuration → Sources</i>")
        identity = self.service.identity()
        self.code.setText(identity.code if identity else "(made when you request to join)")
        self.status.setText(escape(state.describe()))
        on = self.enabled.isChecked()
        self.messaging.setEnabled(on)
        self.join_button.setEnabled(on and bool(call) and bool(self.service.url)
                                    and state.phase in ("no_keys", "not_joined", "call_changed", "refused", "error"))
        self.check_button.setEnabled(on)
        self.export_button.setEnabled(identity is not None)
        self.admin_button.setVisible(state.admin)

    # -- joining -------------------------------------------------------------------------

    def request_join(self) -> None:
        dialog = JoinDialog(self.service.operator_call().strip().upper(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.join_button.setEnabled(False)
        self.status.setText("Sending the request…")

        def done(result, error) -> None:
            if error is not None:
                QMessageBox.warning(self, "Request to join", str(error))
                self.show_state(self.service.state)
                return
            identity = self.service.identity()
            if result.get("status") == "approved":
                text = "This computer is the network's administrator." if result.get("admin") else "Approved."
            else:
                text = (f"Request sent. The administrator approves it in their S2 Watch. Tell them your station code "
                        f"so they know it is yours:\n\n{identity.code if identity else ''}")
            QMessageBox.information(self, "Request to join", text)

        self.service.request_join(dialog.name.text(), dialog.note.text(), dialog.setup_code.text(), done)

    # -- keys ----------------------------------------------------------------------------

    def export_keys(self) -> None:
        identity = self.service.identity()
        if identity is None:
            return
        passphrase, ok = QInputDialog.getText(self, "Export keys", "A passphrase to protect the copy (at least 8 "
                                              "characters):", QLineEdit.EchoMode.Password)
        if not ok:
            return
        if len(passphrase) < 8:
            QMessageBox.warning(self, "Export keys", "The passphrase must be at least 8 characters.")
            return
        again, ok = QInputDialog.getText(self, "Export keys", "The passphrase again:", QLineEdit.EchoMode.Password)
        if not ok or again != passphrase:
            QMessageBox.warning(self, "Export keys", "The passphrases don't match.")
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export keys", str(Path.home() / f"{identity.call}.s2keys"),
                                                    "S2 Watch keys (*.s2keys)")
        if path:
            Path(path).write_bytes(identity.export(passphrase))
            QMessageBox.information(self, "Export keys", "Saved. Keep it, and the passphrase, somewhere safe: "
                                    "anyone with both can send messages as you.")

    def import_keys(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, "Import keys", str(Path.home()), "S2 Watch keys (*.s2keys)")
        if not path:
            return
        passphrase, ok = QInputDialog.getText(self, "Import keys", "The file's passphrase:", QLineEdit.EchoMode.Password)
        if not ok:
            return
        try:
            identity = Identity.import_file(Path(path).read_bytes(), passphrase)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Import keys", str(error))
            return
        current = self.service.identity()
        if current is not None:
            answer = QMessageBox.question(self, "Import keys", f"Replace this computer's keys ({current.call}) with "
                                          f"{identity.call}'s? The current keys are kept in a file beside them.")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.service.replace_identity(identity)
        self.show_state(self.service.state)

    # -- administrator -------------------------------------------------------------------

    def open_admin(self) -> None:
        if self._admin_window is None:
            self._admin_window = AdminDialog(self.service, self.format_time, self)
        self._admin_window.show()
        self._admin_window.raise_()
        self._admin_window.refresh()


class JoinDialog(QDialog):
    def __init__(self, call: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Request to join as {call}")
        explanation = QLabel(
            "S2 Watch makes this computer's keys and sends the request. The administrator sees your call sign, name, "
            "note and station code, and approves the request in their S2 Watch.")
        explanation.setWordWrap(True)
        self.name = QLineEdit()
        self.name.setMaxLength(60)
        self.note = QLineEdit()
        self.note.setMaxLength(300)
        self.note.setPlaceholderText("e.g. MR08, AmRRON member, net control on Tuesdays")
        self.setup_code = QLineEdit()
        self.setup_code.setEchoMode(QLineEdit.EchoMode.Password)
        self.setup_code.setPlaceholderText("leave empty unless you set up the server")
        form = QFormLayout()
        form.addRow("Your name (optional):", self.name)
        form.addRow("Note to the administrator:", self.note)
        form.addRow("Setup code:", self.setup_code)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Send Request")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(explanation)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.resize(520, 200)


def _when(format_time: Callable, seconds) -> str:
    if not seconds:
        return ""
    return format_time(datetime.fromtimestamp(int(seconds), timezone.utc))


class AdminDialog(QDialog):
    """The administrator's window: requests to approve, members, the pause, the day's use."""

    def __init__(self, service: NetworkService, format_time: Callable, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Administer the S2 Watch Network")
        self.service = service
        self.format_time = format_time
        self.paused = QCheckBox("Pause the network for everyone")
        self.paused.setToolTip("Members' messages wait on their computers until you resume it. Your administrator "
                               "requests still work.")
        self.paused.clicked.connect(self._pause_clicked)
        self.usage = QLabel()
        self.usage.setWordWrap(True)
        self.requests = self._table(["Call sign", "Name", "Note", "Requested", "Station code", "Kind"])
        self.members = self._table(["Call sign", "Name", "Status", "Last seen", "Station code"])
        approve = QPushButton("Approve")
        approve.clicked.connect(lambda: self._decide(self.requests, "approve"))
        refuse = QPushButton("Refuse")
        refuse.clicked.connect(lambda: self._decide(self.requests, "refuse"))
        refuse_all = QPushButton("Refuse All Waiting…")
        refuse_all.setToolTip("For a flood of made-up requests: refuses every request listed")
        refuse_all.clicked.connect(self._refuse_all)
        revoke = QPushButton("Revoke")
        revoke.clicked.connect(lambda: self._decide(self.members, "revoke"))
        restore = QPushButton("Restore")
        restore.clicked.connect(lambda: self._decide(self.members, "restore"))
        remove = QPushButton("Remove from List")
        remove.setToolTip("A refused or revoked call sign may then ask to join again")
        remove.clicked.connect(lambda: self._decide(self.members, "remove"))
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        self.error = QLabel()
        self.error.setStyleSheet("color: #b00")
        self.error.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addWidget(self.paused)
        layout.addWidget(self.usage)
        check = QLabel("Before approving, compare the station code with the member (by radio or phone): anyone could "
                       "send a request in their name, but only their computer has their code. A request for a "
                       "<b>new computer</b> is just as easy to fake: approve it only once the member has read you "
                       "the new code.")
        check.setWordWrap(True)
        layout.addWidget(QLabel("<b>Requests waiting</b>"))
        layout.addWidget(check)
        layout.addWidget(self.requests, 1)
        row = QHBoxLayout()
        row.addWidget(approve)
        row.addWidget(refuse)
        row.addStretch(1)
        row.addWidget(refuse_all)
        layout.addLayout(row)
        layout.addWidget(QLabel("<b>Members</b>"))
        layout.addWidget(self.members, 2)
        row = QHBoxLayout()
        for button in (revoke, restore, remove):
            row.addWidget(button)
        row.addStretch(1)
        row.addWidget(refresh)
        layout.addLayout(row)
        layout.addWidget(self.error)
        self.resize(900, 620)

    @staticmethod
    def _table(headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        return table

    def refresh(self) -> None:
        self.error.setText("")
        self.service.admin(lambda client: client.overview(), self._show)

    def _show(self, overview, error) -> None:
        if error is not None:
            self.error.setText(str(error))
            return
        self.show_overview(overview)

    def show_overview(self, overview: dict) -> None:
        self.paused.setChecked(bool(overview.get("paused")))
        usage = overview.get("usage", {})
        limits = overview.get("limits", {})
        self.usage.setText(
            f"Today ({usage.get('day', '')} UTC), estimated: about {usage.get('requests', 0):,} requests of the free "
            f"{usage.get('free_requests', 100000):,} · about {usage.get('writes', 0):,} database writes of the free "
            f"{usage.get('free_writes', 100000):,} · members check in every {usage.get('poll_seconds', 120) // 60} min · "
            f"{overview.get('waiting_deliveries', 0)} messages waiting to be collected · "
            f"{overview.get('approved', 0)} of {limits.get('maxMembers', 100)} members.")
        self.requests.setRowCount(0)
        for request in overview.get("requests", []):
            self._add_row(self.requests, request["call"], [
                request["call"], request.get("name", ""), request.get("note", ""),
                _when(self.format_time, request.get("requested_at")),
                fingerprint(request["sign_key"], request["box_key"]),
                "new computer for a member" if request.get("key_change") else "new member"],
                request["sign_key"])
        self.members.setRowCount(0)
        for member in overview.get("members", []):
            status = member["status"] + (" (administrator)" if member.get("admin") else "")
            self._add_row(self.members, member["call"], [
                member["call"], member.get("name", ""), status, _when(self.format_time, member.get("last_seen")),
                fingerprint(member["sign_key"], member["box_key"])])

    KEY_ROLE = Qt.ItemDataRole.UserRole + 1

    @classmethod
    def _add_row(cls, table: QTableWidget, call: str, values: list[str], sign_key: str = "") -> None:
        row = table.rowCount()
        table.insertRow(row)
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            item.setData(Qt.ItemDataRole.UserRole, call)
            item.setData(cls.KEY_ROLE, sign_key)
            table.setItem(row, column, item)

    def _decide(self, table: QTableWidget, action: str) -> None:
        row = table.currentRow()
        if row < 0:
            return
        call = table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        sign_key = table.item(row, 0).data(self.KEY_ROLE) or ""
        if action == "approve":
            code, kind = table.item(row, 4).text(), table.item(row, 5).text()
            new_computer = kind.startswith("new computer")
            question = (f"Approve {'new keys for ' if new_computer else ''}{call}?\n\n"
                        + (f"Anyone can ask for new keys in {call}'s name. " if new_computer else "")
                        + f"Approve only if {call} has read you this station code, by radio or phone:\n\n    {code}")
            if QMessageBox.question(self, "Approve", question, QMessageBox.StandardButton.Yes
                                    | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        if action in ("revoke", "remove"):
            question = (f"Revoke {call}? They can no longer send or collect messages." if action == "revoke"
                        else f"Remove {call} from the list? They may then ask to join again.")
            if QMessageBox.question(self, "Administer", question) != QMessageBox.StandardButton.Yes:
                return
        self.service.admin(lambda client: client.decide(call, action, sign_key if action == "approve" else ""),
                           self._after)

    def _refuse_all(self) -> None:
        calls = sorted({self.requests.item(row, 0).data(Qt.ItemDataRole.UserRole)
                        for row in range(self.requests.rowCount())})
        if not calls:
            return
        question = (f"Refuse all {len(calls)} requests listed? New members may ask again a day later; requests "
                    "for a new computer are dropped. Requests that arrive after you refreshed are left.")
        if QMessageBox.question(self, "Refuse all", question) != QMessageBox.StandardButton.Yes:
            return
        self.service.admin(lambda client: client.refuse_many(calls), self._after)

    def _pause_clicked(self, paused: bool) -> None:
        self.service.admin(lambda client: client.pause(paused), self._after)

    def _after(self, _result, error) -> None:
        if error is not None:
            self.error.setText(str(error))
        self.refresh()
        self.service.sync_now(refresh_members=True)
