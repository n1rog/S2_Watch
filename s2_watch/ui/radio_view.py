"""The Radio tab: the radio traffic of the watch period as an operator reads it (one row per
report, its copies folded; who sent it to whom; SitReps and StatReps with their own details;
a digest's items under it), with filters and the stations' latest StatReps."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QToolButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from s2_watch.delivery import describe, label
from s2_watch.form_reports import conditions
from s2_watch.radio_traffic import (FILTERS, KINDS, default_nets, details_of, group, matches, station_board,
                                    where_of)
from s2_watch.ui.exercise_style import exercise_brush

ITEM_ROLE = Qt.ItemDataRole.UserRole
COLUMNS = ("Time", "From", "To", "Type", "Where", "Details", "Via", "Message")
STATION_COLUMNS = ("Station", "Last StatRep", "Where", "Conditions", "Via", "Remarks")
WORST = {"Red": "#c62828", "Yellow": "#f9a825"}


class RadioView(QWidget):
    open_item = Signal(object)          # a RadioItem: show it (s2_watch.ui.message_window)
    count_changed = Signal(int)

    def __init__(self, store, format_time, watch_since, parent=None) -> None:
        """``watch_since()``: the start of the watch period (the traffic listed)."""
        super().__init__(parent)
        self.store, self.format_time, self.watch_since = store, format_time, watch_since
        self.items: list = []
        self.chips: dict[str, QToolButton] = {}
        self.chip_group = QButtonGroup(self)
        self.chip_group.setExclusive(True)
        chosen = store.get_setting("radio.filter", "all")
        chips = QHBoxLayout()
        chips.addWidget(QLabel("Show:"))
        for key, label in FILTERS:
            chip = QToolButton()
            chip.setText(label.replace("&", "&&"))
            chip.setCheckable(True)
            chip.setChecked(key == chosen)
            chip.toggled.connect(self._chip_toggled)
            self.chip_group.addButton(chip)
            chips.addWidget(chip)
            self.chips[key] = chip
        if not any(chip.isChecked() for chip in self.chips.values()):
            self.chips["all"].setChecked(True)
        self.chips["mine"].setToolTip("Sent by you, to you, or to one of your nets")
        self.chips["stations"].setToolTip("Each station's latest StatRep, with its conditions")
        chips.addSpacing(12)
        chips.addWidget(QLabel("Station:"))
        self.station = QLineEdit()
        self.station.setPlaceholderText("call sign")
        self.station.setClearButtonEnabled(True)
        self.station.setMaximumWidth(120)
        self.station.setToolTip("Only traffic from or to this station (or @group)")
        self.station.textChanged.connect(self._show)
        chips.addWidget(self.station)
        chips.addWidget(QLabel("My nets:"))
        self.nets = QLineEdit(store.get_setting("radio.nets", ""))
        self.nets.setToolTip("The groups you follow, e.g. @MAGNET, @GHOSTNET, MR09. Empty: the groups you send to.")
        self.nets.setMaximumWidth(220)
        self.nets.editingFinished.connect(self._nets_changed)
        chips.addWidget(self.nets)
        chips.addStretch(1)
        self.on_air = QCheckBox("Heard on air")
        self.on_air.setToolTip("Only what your own rig heard, not what a network's server (Commstat's server, "
                               "the MAGNET backbone) passed on")
        self.on_air.setChecked(store.get_setting("radio.on_air", "0") == "1")
        self.on_air.toggled.connect(self._on_air_toggled)
        chips.addWidget(self.on_air)
        self.large = QCheckBox("Larger text")
        self.large.setChecked(store.get_setting("radio.large_text", "0") == "1")
        self.large.toggled.connect(self._large_toggled)
        chips.addWidget(self.large)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemDoubleClicked.connect(lambda row, _column: self._open(row))
        header = self.tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for column, width in enumerate((110, 80, 100, 70, 110, 220, 170)):
            self.tree.setColumnWidth(column, width)
        self.note = QLabel()
        self.note.setStyleSheet("color: gray")
        layout = QVBoxLayout(self)
        layout.addLayout(chips)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.note)
        self._large_toggled(self.large.isChecked())
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self.refresh)

    # -- data ----------------------------------------------------------------------------

    def data_changed(self) -> None:
        self._timer.start()

    def refresh(self) -> None:
        import sqlite3

        try:
            rows = self.store.radio_traffic(self.watch_since())
        except sqlite3.ProgrammingError:          # the database closed (S2 Watch quitting)
            return
        self.items = group(rows)
        self._show()
        self.count_changed.emit(len(self.items))

    def my_call(self) -> str:
        return self.store.get_setting("operator.callsign", "").strip().upper()

    def my_nets(self) -> list[str]:
        typed = [part.strip() for part in self.nets.text().replace(";", ",").split(",") if part.strip()]
        return typed or default_nets(self.items, self.my_call())

    def chosen(self) -> str:
        return next((key for key, chip in self.chips.items() if chip.isChecked()), "all")

    def shown(self) -> list:
        chosen, station = self.chosen(), self.station.text().strip()
        items = [item for item in self.items if item.covered]          # the coverage's areas only
        items = [item for item in items if item.heard_on_air] if self.on_air.isChecked() else items
        if chosen == "stations":
            board = station_board(items)
            return [item for item in board if matches(item, "all", station=station)] if station else board
        return [item for item in items if matches(item, chosen, self.my_call(), self.my_nets(), station)]

    # -- showing -------------------------------------------------------------------------

    def _chip_toggled(self, checked: bool) -> None:
        if checked:
            self.store.set_setting("radio.filter", self.chosen())
            self._show()

    def _nets_changed(self) -> None:
        self.store.set_setting("radio.nets", self.nets.text().strip())
        self._show()

    def _on_air_toggled(self, on: bool) -> None:
        self.store.set_setting("radio.on_air", "1" if on else "0")
        self._show()

    def _large_toggled(self, on: bool) -> None:
        self.store.set_setting("radio.large_text", "1" if on else "0")
        font = QFont(self.font())
        if on:
            font.setPointSizeF(font.pointSizeF() + 2.5)
        self.tree.setFont(font)

    def _show(self, *_args) -> None:
        stations = self.chosen() == "stations"
        self.tree.clear()
        labels = STATION_COLUMNS if stations else COLUMNS
        self.tree.setColumnCount(len(labels))
        self.tree.setHeaderLabels(labels)
        shown = self.shown()
        for item in shown:
            self.tree.addTopLevelItem(self._station_row(item) if stations else self._row(item))
        if not stations:
            nets = ", ".join(self.my_nets())
            mine = f" · your nets: {nets}" if self.chosen() == "mine" and nets else ""
            self.note.setText(f"{len(shown)} of {len(self.items)} in the watch period{mine}. Double-click for the "
                              "whole message, its copies and source; right-click a row for its station.")
        else:
            self.note.setText(f"{len(shown)} stations' latest StatReps in the watch period. Double-click for the "
                              "StatRep; right-click for the station.")

    def _row(self, item, child: bool = False) -> QTreeWidgetItem:
        message = item.message
        if child:
            number = message.fields.get("digest_item", "")
            kind = f"Item {number.split()[0]}" if number else KINDS.get(item.kind, "")
        else:
            kind = KINDS.get(item.kind, item.kind.title())
        via = ", ".join(item.routes) + (f" · {len(item.copies)} copies" if len(item.copies) > 1 else "")
        values = (self.format_time(item.when), item.sender, item.recipient, kind, where_of(message),
                  details_of(item), "" if child else via, " ".join(item.text.split())[:400])
        row = QTreeWidgetItem([str(value) for value in values])
        row.setData(0, ITEM_ROLE, item)
        row.setToolTip(7, item.text[:1500])
        row.setToolTip(5, details_of(item))
        row.setToolTip(6, "\n".join(f"{self.format_time(copy.received_at)}  {route_line(copy.message)}"
                                     for copy in item.copies))
        if item.urgency == "high" and item.newsworthy:
            bold = QFont(self.tree.font())
            bold.setBold(True)
            for column in range(len(values)):
                row.setFont(column, bold)
        if item.exercise == "exercise":
            for column in range(len(values)):
                row.setBackground(column, exercise_brush())
        if item.garbled:
            row.setForeground(5, QBrush(QColor("#b26a00")))
        for part in item.children:
            row.addChild(self._row(part, child=True))
        return row

    def _station_row(self, item) -> QTreeWidgetItem:
        found = conditions(item.message)
        bad = [f"{label} {colour}" for label, _value, colour in found if colour in ("Red", "Yellow")]
        known = [colour for _label, _value, colour in found if colour != "Unknown"]
        summary = ", ".join(bad) if bad else ("All Green" if known else "not given")
        values = (item.sender, self.format_time(item.when), where_of(item.message), summary,
                  ", ".join(item.routes), " ".join(item.text.split())[:300])
        row = QTreeWidgetItem([str(value) for value in values])
        row.setData(0, ITEM_ROLE, item)
        worst = "Red" if any("Red" in part for part in bad) else "Yellow" if bad else ""
        if worst:
            row.setBackground(3, QBrush(QColor(WORST[worst])))
            row.setForeground(3, QBrush(QColor("white" if worst == "Red" else "black")))
        elif known:
            row.setForeground(3, QBrush(QColor("#2e7d32")))
        row.setToolTip(3, "\n".join(f"{label}: {value}" for label, value, _colour in found))
        return row

    def selected_item(self):
        row = self.tree.currentItem()
        return row.data(0, ITEM_ROLE) if row is not None else None

    def _open(self, row: QTreeWidgetItem) -> None:
        item = row.data(0, ITEM_ROLE)
        if item is not None:
            self.open_item.emit(item)

    def _menu(self, point) -> None:
        row = self.tree.itemAt(point)
        item = row.data(0, ITEM_ROLE) if row is not None else None
        if item is None:
            return
        menu = QMenu(self)
        menu.addAction("Open message…").triggered.connect(lambda: self.open_item.emit(item))
        for call in dict.fromkeys(call for call in (item.sender, item.recipient) if call):
            if call.startswith("@") or call.upper().startswith("MR"):
                menu.addAction(f"Only traffic of {call}").triggered.connect(
                    lambda _checked=False, call=call: self.station.setText(call))
                continue
            menu.addAction(f"Only traffic of {call}").triggered.connect(
                lambda _checked=False, call=call: self.station.setText(call))
            menu.addAction(f"About station {call}…").triggered.connect(
                lambda _checked=False, call=call: self.open_item.emit(("station", call)))
        menu.exec(self.tree.viewport().mapToGlobal(point))


def route_line(message) -> str:
    """"MagCommstat (IC-705): heard on the air by your station (IC-705)"."""
    how = describe(message)
    return f"{label(message)}: {how}" if how else label(message)


def watch_start(hours: int, now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)) - timedelta(hours=hours)
