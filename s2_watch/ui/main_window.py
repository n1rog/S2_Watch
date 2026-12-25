import json
import re
import sqlite3
from html import escape
from pathlib import Path
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import QByteArray, QMetaObject, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QBrush, QColor, QDesktopServices, QFont, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMessageBox, QPushButton, QSpinBox,
    QTableWidget, QTableWidgetItem,
    QFileDialog, QSystemTrayIcon, QTabWidget, QVBoxLayout, QHBoxLayout,
    QWidget, QMenu, QToolButton, QWidgetAction, QAbstractItemView, QInputDialog, QButtonGroup, QStackedWidget, QSplitter,
)

from s2_watch.exercise import EXERCISE, exercise_kind
from s2_watch.ui.exercise_style import BADGE as EXERCISE_BADGE, tint_row
from s2_watch import REPOSITORY_URL, __version__ as APP_VERSION
from s2_watch.backups import back_up_in_background, backup_folder
from s2_watch.s2_report import DEFAULT_MAGCON, briefing_report as s2_briefing_report, followup_report as s2_followup_report, js8_report
from s2_watch.followup import FollowUpFacts
from s2_watch.ui.reports_view import ReportsView
from s2_watch.ui.review_view import ReviewView
from s2_watch.ui.radio_view import RadioView, watch_start
from s2_watch.ui.messages_view import MessagesView
from s2_watch.ui.network_dialog import NetworkDialog
from s2_watch.network.service import NetworkService
from s2_watch.radio_traffic import enrich, recipient_of, sender_of
from s2_watch.ui.message_window import MessageWindow, flmsg_folder
from s2_watch.review import exercise_groups, review_items
from s2_watch.concern import concern, situation_summary
from s2_watch import focus, world
from s2_watch.focus import FocusArea
from s2_watch.background import event_background, period_background
from s2_watch.event_assessment import DISCUSS_PROMPT, assess_event, event_brief, fill_report
from s2_watch.silence import quiet_near
from s2_watch.ui.focus_area_dialog import FocusAreaDialog
from s2_watch.adapters.analyst import AnalystAdapter, entry_message
from s2_watch.ui.analyst_entry_dialog import AnalystEntriesDialog, AnalystEntryDialog
from s2_watch.ui.fix_location_dialog import FixLocationDialog
from s2_watch.ui.help_view import HelpDialog
from s2_watch.ui.keyword_noise_dialog import KeywordNoiseDialog
from s2_watch.ui.grip_splitter import GripSplitter
from s2_watch.ui.update_button import UpdateButton
from s2_watch.ui.senders_dialog import SendersDialog
from s2_watch.ui.event_detail import EventDetail
from s2_watch.ui.events_view import EventsTable, EventsView, search_box
from s2_watch.ui.misses_view import MissesView
from s2_watch.missed_news import MissedNewsScanner
from s2_watch.events import (incident_key, incident_marks, key_terms, place_from_locations, place_title, report_hazards,
                             set_quiet_hours)
from s2_watch.monitoring import legacy_message_key, message_key
from s2_watch.ui.followup_dialog import FollowUpDialog
from s2_watch.ui.briefing_dialog import BriefingPeriodDialog
from s2_watch import report_files
from s2_watch.briefing_periods import (BRIEFING_TIMES_SETTING, LAST_BRIEFING_SETTING, LAST_SCHEDULED_SETTING,
                                       briefing_times, due_briefing, hours_between, last_briefing, period_start)


class SortableTableItem(QTableWidgetItem):
    def __lt__(self, other: QTableWidgetItem) -> bool:
        left_timestamp = self.data(Qt.ItemDataRole.UserRole)
        right_timestamp = other.data(Qt.ItemDataRole.UserRole)
        if left_timestamp and right_timestamp:
            return str(left_timestamp) < str(right_timestamp)
        return super().__lt__(other)


class PriorityItem(QTableWidgetItem):
    """Newsworthiness time cell: sorts by focus-region priority, then by the real time
    (the displayed "Sep-26-26" text would sort alphabetically across months)."""

    SORT_ROLE = Qt.ItemDataRole.UserRole + 3

    def __lt__(self, other: QTableWidgetItem) -> bool:
        mine, theirs = self.data(self.SORT_ROLE), other.data(self.SORT_ROLE)
        if mine is not None and theirs is not None:
            return str(mine) < str(theirs)
        return super().__lt__(other)


from s2_watch.adapters.js8call_tcp import JS8CallTcpAdapter
from s2_watch.adapters.magcommstat_sqlite import MagCommstatSQLiteAdapter
from s2_watch.adapters.commstat_sqlite import CommstatSQLiteAdapter
from s2_watch.adapters.flmsg_files import FLMSGFileAdapter
from s2_watch.adapters.js8superspotter_sqlite import JS8SuperSpotterSQLiteAdapter
from s2_watch.adapters.varac_sqlite import VarACSQLiteAdapter
from s2_watch.analysis.base import AnalysisResult
from s2_watch.analysis.base import NewsAnalyzer
from s2_watch.analysis.ollama import HybridNewsAnalyzer, OllamaNewsAnalyzer, draft_s2_assessment, readable_text
from s2_watch.analysis.rules import RuleBasedNewsAnalyzer
from s2_watch.analysis.categories import NEWS_CATEGORIES
from s2_watch.models import ANY_APPLICATION, APPLICATIONS, Message, WatchForm
from s2_watch.adapters.osint import OsintAdapter
from s2_watch.forms_io import forms_from_json, forms_to_json
from s2_watch.monitor_worker import MonitorConfig, MonitorWorker, ProcessedMessage
from s2_watch.storage import SQLiteStore
from s2_watch.ui.icons import app_icon
from s2_watch.ui.map_view import MapView
from s2_watch.ui.metrics_view import MetricsView
from s2_watch.overlays import AircraftPoller, NwsAlertsPoller, parse_aircraft_list
from s2_watch.corroboration import corroborate, official_items
from s2_watch.digest import digest_label
from s2_watch.default_forms import install_default_forms
from s2_watch.adapters import osint as osint_sources
from s2_watch.adapters import osint_more
from s2_watch.adapters.aprs_is import AprsIsAdapter
from s2_watch.geocoding import NominatimGeocoder
from s2_watch.locating import LocationResolver, message_hash
from s2_watch.ui.watch_form_dialog import WatchFormDialog
from s2_watch.ui.watch_forms_view import WatchFormsPage


# Official items the BACKGROUND section draws on (besides NWS alerts).
BACKGROUND_KINDS = {"FEMA DECLARATION", "SPACE WEATHER"}


class MainWindow(QMainWindow):
    worker_config = Signal(object)  # MonitorConfig, delivered to the polling thread
    backup_finished = Signal(object, object)  # backup path or None, error or None (from a thread)
    # On-screen tables keep only the newest rows; everything stays searchable in History.
    LIVE_ROWS_LIMIT = 2000
    ANALYSIS_ROWS_LIMIT = 1000
    LIVE_COLUMNS = ("Time", "Application", "From", "To", "Watch form", "Message")
    ANALYSIS_COLUMNS = (
        "Time", "Application", "Watch form", "Result", "Status", "Official", "Region", "Category", "Urgency",
        "Confidence", "Seen", "Summary", "Message", "File",
    )
    OFFICIAL_COLUMN = ANALYSIS_COLUMNS.index("Official")
    LOCATIONS_ROLE = Qt.ItemDataRole.UserRole + 5
    REGION_COLUMN = ANALYSIS_COLUMNS.index("Region")
    REGION_ROLE = Qt.ItemDataRole.UserRole + 4
    SEEN_COLUMN = ANALYSIS_COLUMNS.index("Seen")
    STATUS_COLUMN = ANALYSIS_COLUMNS.index("Status")
    # Report triage: (status, label with icon so it never relies on colour, shortcut).
    STATUS_ACTIONS = (
        ("interest", "★ Of interest", "I"),
        ("followup", "↪ Follow-up created", "F"),
        ("ignored", "⊘ Ignored", "X"),
        ("", "Clear label", "C"),
    )
    STATUS_LABELS = {status: label for status, label, _key in STATUS_ACTIONS if status}
    REPORT_ROLE = Qt.ItemDataRole.UserRole + 2
    STATUS_ROLE = Qt.ItemDataRole.UserRole + 6
    # Reports labelled these stay listed however many rows Newsworthiness is set to show.
    PINNED_STATUSES = ("interest", "followup")

    NOTICES_KEPT = 20

    def __init__(self, database_path: str = "s2_watch.db") -> None:
        super().__init__()
        self.setWindowTitle(f"S2 Watch {APP_VERSION}")
        self.resize(800, 500)
        self.database_path = database_path
        self.store = SQLiteStore(database_path)
        from s2_watch.nws_relay import learn_from

        learn_from(self.store)      # the states each station's relayed NWS alerts name (map places)
        self.notices: list[tuple[datetime, str]] = []      # newest first (notify)
        # MARS regions the operator focuses on; empty = the whole U.S. is treated the same.
        self.focus_regions: set[int] = {
            int(value) for value in self.store.get_setting("focus.regions", "").split(",") if value.strip().isdigit()
        }
        # And optionally an area of responsibility: a radius around a place.
        focus.set_area(FocusArea.from_json(self.store.get_setting("focus.area", "")))
        # Which parts of the world S2 Watch reports from (the U.S. alone by default).
        world.set_coverage(self.store.get_setting("coverage.areas", "us").split(","))
        self.host = QLineEdit(self.store.get_setting("js8call.host", "127.0.0.1"))
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        try:
            saved_port = int(self.store.get_setting("js8call.port", "2442"))
        except ValueError:
            saved_port = 2442
        self.port.setValue(saved_port if 1 <= saved_port <= 65535 else 2442)
        self.review_duration = QComboBox()
        review_options = (
            ("3 hours", 3), ("6 hours", 6), ("12 hours", 12), ("24 hours", 24),
            ("2 days", 48), ("5 days", 120), ("1 week", 168),
            ("2 weeks", 336), ("1 month", 720),
        )
        for label, hours in review_options:
            self.review_duration.addItem(label, hours)
        try:
            saved_hours = int(self.store.get_setting("review.hours", "24"))
        except ValueError:
            saved_hours = 24
        index = self.review_duration.findData(saved_hours)
        self.review_duration.setCurrentIndex(index if index >= 0 else self.review_duration.findData(24))
        self.review_duration.currentIndexChanged.connect(self.review_duration_changed)
        self.news_rows = QSpinBox()
        self.news_rows.setRange(1, 400)
        try:
            saved_news_rows = int(self.store.get_setting("news.rows", "10"))
        except ValueError:
            saved_news_rows = 10
        self.news_rows.setValue(min(400, max(1, saved_news_rows)))
        self.news_rows.valueChanged.connect(self.news_rows_changed)
        self.theme = self.create_choice_group(
            (("Light", "light"), ("Dark", "dark")),
            self.store.get_setting("ui.theme", "light"),
            self.theme_changed,
        )
        self.apply_theme(self.theme.checkedAction().data())
        self.time_zone = QComboBox()
        self.time_zone.addItem("Local time", "local")
        self.time_zone.addItem("Zulu (UTC)", "utc")
        saved_time_zone = self.store.get_setting("display.time_zone", "local")
        self.time_zone.setCurrentIndex(max(0, self.time_zone.findData(saved_time_zone)))
        self.time_zone.currentIndexChanged.connect(self.time_zone_changed)
        self.magcommstat_path = QLineEdit(
            self.store.get_setting(
                "magcommstat.database",
                str(Path.home() / ".local/share/MagCommstat/traffic.db3"),
            )
        )
        self.commstat_path = QLineEdit(
            self.store.get_setting(
                "commstat.database",
                str(Path.home() / "MyApps/Commstat/traffic.db3"),
            )
        )
        self.flmsg_path = QLineEdit(
            self.store.get_setting(
                "flmsg.directory",
                str(Path.home() / ".nbems/ICS/messages"),
            )
        )
        self.superspotter_path = QLineEdit(
            self.store.get_setting(
                "js8superspotter.database",
                str(Path.home() / "MyApps/SpotterX/js8spotter.db"),
            )
        )
        self.varac_path = QLineEdit(self.store.get_setting("varac.database", str(Path.home() / ".wine/drive_c/VarAC/VarAC.db")))
        self.varac_path.setToolTip("VarAC.db in VarAC's program folder (under Wine: ~/.wine/drive_c/VarAC/VarAC.db). "
                                   "Read only: broadcasts, Inbox VarAC mail and incoming chat.")
        connect = QPushButton("Connect to monitored applications")
        connect.clicked.connect(self.connect_js8call)
        self.status = QLabel("Disconnected")
        self.application_status_lights: dict[str, QLabel] = {}
        status_group = QVBoxLayout()
        status_group.addWidget(QLabel("Application status"))
        for application in APPLICATIONS:
            light = QLabel(f"● {application}: Disconnected")
            light.setStyleSheet("color: #c62828;")
            self.application_status_lights[application] = light
            status_group.addWidget(light)
        self.alerts_enabled = QCheckBox("Show desktop alerts for newsworthy messages")
        self.alerts_enabled.setChecked(self.store.get_setting("alerts.enabled", "1") == "1")
        self.alerts_enabled.stateChanged.connect(self.alert_settings_changed)
        self.alert_high_urgency = QCheckBox("Alert only for high urgency")
        self.alert_high_urgency.setChecked(
            self.store.get_setting("alerts.high_urgency_only", "0") == "1"
        )
        self.alert_high_urgency.stateChanged.connect(self.alert_settings_changed)
        self.analysis_mode = self.create_choice_group(
            (("Rules only", "rules"), ("Local Ollama with rules fallback", "ollama")),
            self.store.get_setting("analysis.mode", "rules"),
            self.analysis_mode_changed,
        )
        self.ollama_model = QLineEdit(self.store.get_setting("ollama.model", "llama3.2"))
        self.ollama_endpoint = QLineEdit(
            self.store.get_setting("ollama.endpoint", "http://127.0.0.1:11434")
        )
        self.ollama_model.editingFinished.connect(self.analysis_settings_changed)
        self.ollama_endpoint.editingFinished.connect(self.analysis_settings_changed)
        # Assessing a whole event needs a larger model than classifying one message.
        self.ollama_assessment_model = QLineEdit(self.store.get_setting("ollama.assessment_model", "qwen2.5:7b"))
        self.ollama_assessment_model.setPlaceholderText("the Ollama model above")
        self.ollama_assessment_model.setToolTip(
            "Used for AI assessment of events and for Suggest assessment in MAGNET drafts. A 7–8B model "
            "(qwen2.5:7b, llama3.1:8b) sticks to the reports; a 3B model invents and misreads trends. "
            "Install with: ollama pull qwen2.5:7b")
        self.ollama_assessment_model.editingFinished.connect(lambda: self.store.set_setting(
            "ollama.assessment_model", self.ollama_assessment_model.text().strip()))
        self.watch_forms_page = WatchFormsPage(
            {key: (label, f"every {osint_sources.SCHEDULE.get(key, 30)} min")
             for key, label in osint_sources.SOURCE_LABELS.items()},
            self.enabled_osint_sources())
        self.watch_forms_page.toggled.connect(self.form_toggled)
        self.watch_forms_page.add_requested.connect(self.add_form)
        self.watch_forms_page.edit_requested.connect(self.edit_form)
        self.watch_forms_page.remove_requested.connect(self.remove_form)
        self.watch_forms_page.import_requested.connect(self.import_forms)
        self.watch_forms_page.export_requested.connect(self.export_forms)
        self.watch_forms_page.osint_source_toggled.connect(self.osint_source_toggled)
        self.messages = QTableWidget(0, len(self.LIVE_COLUMNS))
        self.messages.setHorizontalHeaderLabels(self.LIVE_COLUMNS)
        self.messages.setWordWrap(False)
        self.messages.setAlternatingRowColors(True)
        self.messages.horizontalHeader().setStretchLastSection(True)
        self.messages.setSortingEnabled(True)
        self.messages.cellDoubleClicked.connect(self.show_message_details)
        # Newsworthiness shows one row per report; "Seen" counts its copies and sources.
        self.analysis = QTableWidget(0, len(self.ANALYSIS_COLUMNS))
        self.analysis.setHorizontalHeaderLabels(self.ANALYSIS_COLUMNS)
        self._report_items: dict[int, QTableWidgetItem] = {}
        self.analysis.setWordWrap(False)
        self.analysis.setAlternatingRowColors(True)
        self.analysis.horizontalHeader().setStretchLastSection(True)
        self.analysis.setSortingEnabled(True)
        self.analysis.sortItems(0, Qt.SortOrder.DescendingOrder)
        self.analysis.cellClicked.connect(self.focus_analysis_message)
        self.analysis.cellDoubleClicked.connect(self.show_analysis_details)
        # Label one or many reports: select rows, then right-click or use the shortcuts.
        self.analysis.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.analysis.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.analysis.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.analysis.customContextMenuRequested.connect(self.show_report_menu)
        self.report_actions: list[QAction] = []
        for status, label, key in self.STATUS_ACTIONS:
            action = QAction(label, self.analysis)
            action.setShortcut(QKeySequence(key))
            action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
            action.triggered.connect(lambda _checked=False, status=status: self.mark_selected_reports(status))
            self.analysis.addAction(action)
            self.report_actions.append(action)
        self.edit_note_action = QAction("Edit note…", self.analysis)
        self.edit_note_action.setShortcut(QKeySequence("N"))
        self.edit_note_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        self.edit_note_action.triggered.connect(self.edit_selected_note)
        self.analysis.addAction(self.edit_note_action)
        self.history_search = QLineEdit()
        self.history_search.setPlaceholderText("Search words or a call sign, e.g. K9DGY yemen")
        self.history_search.setClearButtonEnabled(True)
        # As you type (after a pause), and on Enter.
        self._history_timer = QTimer(self)
        self._history_timer.setSingleShot(True)
        self._history_timer.setInterval(400)
        self._history_timer.timeout.connect(self.search_history)
        self.history_search.textChanged.connect(lambda _text: self._history_timer.start())
        self.history_search.returnPressed.connect(self.search_history)
        self.history_category = QComboBox()
        self.history_category.addItem("Any category", "")
        self.history_category.addItems(NEWS_CATEGORIES)
        self.history_urgency = QComboBox()
        self.history_urgency.addItem("Any urgency", "")
        for urgency in ("low", "medium", "high"):
            self.history_urgency.addItem(urgency.title(), urgency)
        self.history_newsworthy = QCheckBox("Newsworthy only")
        self.history_category.currentIndexChanged.connect(lambda _index: self.search_history())
        self.history_urgency.currentIndexChanged.connect(lambda _index: self.search_history())
        self.history_newsworthy.toggled.connect(lambda _on: self.search_history())
        search_history = QPushButton("Search history")
        search_history.clicked.connect(self.search_history)
        self.history = QListWidget()
        self.map_view = MapView()
        self.map_view.set_show_exercise(self.exercise_in_progress())   # drill markers only during an exercise
        self.map_view._bridge.message_selected.connect(self.select_analysis_message)
        self.map_view._bridge.event_requested.connect(self.select_analysis_message)
        self.map_view._bridge.reports_requested.connect(self.show_marker_reports)
        self._message_reports: dict[str, int] = {}     # a map marker's message -> its report
        self._alert_target: tuple[str, int | str | None] = ("", None)   # what clicking the latest alert opens
        self.map_application_filters: dict[str, QCheckBox] = {}
        self.map_category_filters: dict[str, QCheckBox] = {}
        map_filter_layout = QVBoxLayout()
        map_filter_layout.addWidget(QLabel("Map filters"))
        self.map_filter_panel = QWidget()
        self.map_filter_panel.setLayout(map_filter_layout)
        self.map_legend_filter = QCheckBox("Show map icon legend")
        self.map_legend_filter.setChecked(
            self.store.get_setting("map.legend.visible", "1") == "1"
        )
        self.map_legend_filter.stateChanged.connect(self.map_legend_changed)
        map_filter_layout.addWidget(self.map_legend_filter)
        self.map_radar_filter = QCheckBox("Show weather radar")
        self.map_radar_filter.setChecked(
            self.store.get_setting("map.radar.visible", "0") == "1"
        )
        self.map_radar_filter.stateChanged.connect(self.map_radar_changed)
        map_filter_layout.addWidget(self.map_radar_filter)
        # Optional overlays, each remembered: (map overlay, setting key, label, tooltip).
        self.map_overlay_filters: dict[str, QCheckBox] = {}
        for overlay, label, tooltip in (
            ("nws", "Show NWS watches && warnings",
             "Active National Weather Service alerts, coloured by severity (needs internet; refreshed every 5 minutes)."),
            ("coverage", "Show station coverage",
             "Shades each grid square by when a station there was last heard, so quiet areas stand out."),
            ("greyline", "Show day / night (grey line)",
             "Shades the night side of the Earth; HF propagation changes along the grey line."),
            ("aircraft", "Show aircraft (ADS-B)",
             "All U.S. traffic at every zoom level: general aviation, airliners, helicopters, air ambulances, "
             "military and emergency squawks (7500/7600/7700). Free community ADS-B data (adsb.lol, adsb.fi); "
             "needs internet, about 3-4 GB a day while civilian or medevac aircraft are shown."),
        ):
            checkbox = QCheckBox(label)
            checkbox.setToolTip(tooltip)
            checkbox.setChecked(self.store.get_setting(f"map.{overlay}.visible", "0") == "1")
            checkbox.stateChanged.connect(lambda _state, overlay=overlay: self.map_overlay_changed(overlay))
            self.map_overlay_filters[overlay] = checkbox
            map_filter_layout.addWidget(checkbox)
        # Aircraft types, indented under "Show aircraft", each remembered.
        self.aircraft_kind_filters: dict[str, QCheckBox] = {}
        self.aircraft_kind_lists: dict[str, QLineEdit] = {}
        aircraft_kinds = QVBoxLayout()
        aircraft_kinds.setContentsMargins(24, 0, 0, 0)
        aircraft_kinds.setSpacing(2)
        for kind, label, tooltip in (
            ("civil", "Civilian (yellow)", "Airliners, general aviation, helicopters and other civil traffic."),
            ("military", "Military (blue)", "Aircraft flagged military in the ADS-B data."),
            ("medical", "Medevac (red)", "Air ambulances: medical callsigns or registered to air-medical operators."),
            ("emergency", "Emergencies (black ring) — always show",
             "Squawk 7500/7600/7700 or a declared emergency; shown even when the aircraft's type is hidden. "
             "Off: emergencies follow their type."),
        ):
            checkbox = QCheckBox(label)
            checkbox.setToolTip(tooltip)
            checkbox.setChecked(self.store.get_setting(f"map.aircraft.kind.{kind}", "1") == "1")
            checkbox.stateChanged.connect(self.aircraft_kinds_changed)
            self.aircraft_kind_filters[kind] = checkbox
            if kind == "emergency":
                aircraft_kinds.addWidget(checkbox)
                continue
            # Beside each type: only these aircraft of it (empty shows them all).
            only = QLineEdit(self.store.get_setting(f"map.aircraft.only.{kind}", ""))
            only.setPlaceholderText("all — or only these…")
            only.setClearButtonEnabled(True)
            only.setToolTip(
                "Show only these aircraft of this type: tail numbers, callsigns or ICAO addresses, separated by "
                "commas or spaces, e.g. N911LF, LIFE*, AE4D4D. * matches anything (REACH* is every REACH flight). "
                "Capitals and dashes don't matter. Leave empty to show them all. Emergencies still show.")
            only.editingFinished.connect(self.aircraft_lists_changed)
            # The clear button empties the box without finishing an edit: apply that at once.
            only.textChanged.connect(lambda text: text or self.aircraft_lists_changed())
            self.aircraft_kind_lists[kind] = only
            row = QHBoxLayout()
            row.setSpacing(6)
            row.addWidget(checkbox)
            row.addWidget(only, 1)
            aircraft_kinds.addLayout(row)
        map_filter_layout.addLayout(aircraft_kinds)
        self.aircraft_lists_changed()
        self.nws_poller = NwsAlertsPoller(parent=self)
        self.nws_poller.alerts_ready.connect(self.map_view.set_nws_alerts)
        # Alerts are fetched all the time (not only when the NWS layer is shown) to
        # corroborate radio reports.
        self.nws_alerts: list[dict] = []
        # Official OSINT items (USGS, SPC, NIFC, FEMA, FAA) that can confirm reports too.
        self.official: list = []
        self._official_resolver = LocationResolver()
        self.official_timer = QTimer(self)
        self.official_timer.setInterval(5 * 60 * 1000)
        self.official_timer.timeout.connect(self.refresh_official)
        self.official_timer.start()
        self.nws_poller.alerts_ready.connect(self.nws_alerts_updated)
        self.nws_poller.failed.connect(self.map_view.set_nws_error)
        self.aircraft_poller = AircraftPoller(parent=self)
        self.aircraft_poller.aircraft_ready.connect(self.map_view.set_aircraft)
        self.aircraft_poller.failed.connect(self.map_view.set_aircraft_error)
        self.map_view._bridge.view_changed.connect(self.aircraft_poller.set_view)
        self.map_online_tiles = QCheckBox("Use online map tiles (OpenStreetMap)")
        self.map_online_tiles.setToolTip(
            "When off, or when there is no network, the map uses its built-in offline base map."
        )
        self.map_online_tiles.setChecked(self.store.get_setting("map.tiles.online", "1") == "1")
        self.map_online_tiles.stateChanged.connect(self.map_online_tiles_changed)
        map_filter_layout.addWidget(self.map_online_tiles)
        self.map_regions_filter = QCheckBox("Show MARS regions")
        self.map_regions_filter.setChecked(
            self.store.get_setting("map.regions.visible", "1") == "1"
        )
        self.map_regions_filter.stateChanged.connect(self.map_regions_changed)
        map_filter_layout.addWidget(self.map_regions_filter)
        map_filter_layout.addWidget(QLabel("Show location types"))
        self.map_station_filter = QCheckBox("Station locations")
        self.map_news_filter = QCheckBox("News locations")
        self.map_region_location_filter = QCheckBox("General locations (state / MARS region)")
        self.map_kind_filters = {
            "station": self.map_station_filter, "news": self.map_news_filter, "region": self.map_region_location_filter,
        }
        for kind, checkbox in self.map_kind_filters.items():
            checkbox.setChecked(self.store.get_setting(f"map.filter.kind.{kind}", "1") == "1")
            checkbox.stateChanged.connect(self.map_filters_changed)
            map_filter_layout.addWidget(checkbox)
        map_filter_layout.addWidget(QLabel("Show source applications"))
        for application in APPLICATIONS:
            checkbox = QCheckBox(application)
            checkbox.setChecked(
                self.store.get_setting(f"map.filter.application.{application}", "1") == "1"
            )
            checkbox.stateChanged.connect(self.map_filters_changed)
            self.map_application_filters[application] = checkbox
            map_filter_layout.addWidget(checkbox)
        map_filter_layout.addWidget(QLabel("Show categories"))
        for category in (*NEWS_CATEGORIES, "routine"):
            checkbox = QCheckBox(category)
            checkbox.setChecked(
                self.store.get_setting(f"map.filter.category.{category}", "1") == "1"
            )
            checkbox.stateChanged.connect(self.map_filters_changed)
            self.map_category_filters[category] = checkbox
            map_filter_layout.addWidget(checkbox)
        self.map_outages_only = QCheckBox("Power outages only (the ⚡ markers)")
        self.map_outages_only.setChecked(self.store.get_setting("map.filter.outages_only", "0") == "1")
        self.map_outages_only.stateChanged.connect(self.map_filters_changed)
        map_filter_layout.addWidget(self.map_outages_only)
        self.geocoding_enabled = QCheckBox("Enable place-name geocoding (sends place names to OpenStreetMap)")
        self.geocoding_enabled.setChecked(self.store.get_setting("geocoding.enabled", "0") == "1")
        self.geocoding_enabled.stateChanged.connect(self.geocoding_setting_changed)
        ollama_layout = QFormLayout()
        ollama_layout.addRow("Ollama model", self.ollama_model)
        ollama_layout.addRow("Ollama endpoint", self.ollama_endpoint)
        ollama_layout.addRow("Event assessment model", self.ollama_assessment_model)
        self.ollama_dialog = self.create_settings_dialog("Ollama Settings", ollama_layout)

        watch_forms_layout = QVBoxLayout()
        watch_forms_layout.addWidget(self.watch_forms_page)
        self.watch_forms_dialog = self.create_settings_dialog("Watch Forms", watch_forms_layout)
        self.watch_forms_dialog.resize(980, 720)

        display_layout = QFormLayout()
        display_layout.addRow("Time Format:", self.time_zone)
        self.news_rows.setToolTip("Reports marked Of interest or Follow-up are always shown")
        display_layout.addRow("Newsworthiness rows shown:", self.news_rows)
        self.quiet_hours = QSpinBox()
        self.quiet_hours.setRange(2, 72)
        self.quiet_hours.setSuffix(" hours")
        self.quiet_hours.setValue(int(self.store.get_setting("events.quiet_hours", "12") or 12))
        self.quiet_hours.setToolTip("An event with no new reports for this long shows as Quiet "
                                    "(it may be over; briefings say how long it has been quiet)")
        set_quiet_hours(self.quiet_hours.value())
        self.quiet_hours.valueChanged.connect(self.quiet_hours_changed)
        display_layout.addRow("Events go quiet after:", self.quiet_hours)
        display_layout.addRow(self.alerts_enabled)
        display_layout.addRow(self.alert_high_urgency)
        display_layout.addRow(self.geocoding_enabled)
        self.software_rendering = QCheckBox("Software map rendering (if map icons vanish while zooming)")
        self.software_rendering.setToolTip(
            "Draws the map without the graphics card. Fixes markers, aircraft and regions disappearing "
            "during zoom with some graphics drivers. Takes effect the next time S2 Watch starts.")
        self.software_rendering.setChecked(self.store.get_setting("map.rendering", "hardware") == "software")
        self.software_rendering.toggled.connect(self.map_rendering_changed)
        display_layout.addRow(self.software_rendering)
        self.display_dialog = self.create_settings_dialog("Display", display_layout)

        sources_layout = QFormLayout()
        # The operator's call sign: on reports and briefings (FROM, DE), research packets, accepted assessments.
        self.operator_callsign = QLineEdit(self.store.get_setting("operator.callsign", "").strip().upper())
        self.operator_callsign.setPlaceholderText("e.g. N0ABC")
        self.operator_callsign.setToolTip("Your call sign: it signs your reports, briefings and JS8Call messages "
                                          "(DE N0ABC), research packets and the assessments you accept")
        self.operator_callsign.editingFinished.connect(self.operator_callsign_changed)
        sources_layout.addRow("Your call sign", self.operator_callsign)
        sources_layout.addRow("JS8Call TCP host", self.host)
        sources_layout.addRow("JS8Call TCP port", self.port)
        sources_layout.addRow("MagCommstat database", self.magcommstat_path)
        sources_layout.addRow("Commstat database", self.commstat_path)
        sources_layout.addRow("FLMSG message directory", self.flmsg_path)
        sources_layout.addRow("JS8SuperSpotter database", self.superspotter_path)
        sources_layout.addRow("VarAC database", self.varac_path)
        sources_layout.addRow("Review existing feeder data from:", self.review_duration)
        callsign = self.store.get_setting("operator.callsign", "").strip().upper()
        self.aprs_enabled = QCheckBox("Read APRS bulletins from APRS-IS (internet, receive-only)")
        self.aprs_enabled.setChecked(self.store.get_setting("aprs.enabled", "0") == "1")
        self.aprs_login = QLineEdit(self.store.get_setting("aprs.login", f"{callsign}-13" if callsign else ""))
        self.aprs_login.setPlaceholderText("your call sign with an SSID, e.g. N0ABC-13")
        self.aprs_login.setToolTip("APRS-IS servers refuse anonymous logins. Receive-only (passcode -1): nothing is "
                                   "sent to RF. Use an SSID your own APRS software doesn't use.")
        self.aprs_enabled.toggled.connect(self.aprs_settings_changed)
        self.aprs_login.editingFinished.connect(self.aprs_settings_changed)
        self.firms_key = QLineEdit(self.store.get_setting("osint.firms_key", ""))
        self.firms_key.setPlaceholderText("free key from firms.modaps.eosdis.nasa.gov/api/map_key")
        self.firms_key.setToolTip("Turns on satellite fire detections (Watch Forms → OSINT sources). Kept on this "
                                  "computer and sent only to NASA FIRMS.")
        osint_more.set_firms_key(self.firms_key.text())
        self.firms_key.editingFinished.connect(self.firms_key_changed)
        sources_layout.addRow("NASA FIRMS map key:", self.firms_key)
        sources_layout.addRow(self.aprs_enabled)
        sources_layout.addRow("APRS-IS login:", self.aprs_login)
        sources_layout.addRow(connect)
        sources_layout.addRow(status_group)
        self.sources_dialog = self.create_settings_dialog("Sources", sources_layout)
        self.sources_dialog.finished.connect(lambda _result: self.operator_callsign_changed())

        configuration_menu = self.menuBar().addMenu("Configuration")
        analysis_menu = configuration_menu.addMenu("Analysis Mode")
        analysis_menu.addActions(self.analysis_mode.actions())
        analysis_menu.addSeparator()
        analysis_menu.addAction("Ollama settings…").triggered.connect(
            lambda: self.open_settings_dialog(self.ollama_dialog)
        )
        self.missed_check_action = analysis_menu.addAction("Check unmatched radio traffic in the background (Ollama)")
        self.missed_check_action.setCheckable(True)
        self.missed_check_action.setChecked(self.store.get_setting("missed.enabled", "1") == "1")
        self.missed_check_action.setToolTip("Lets the model read the radio messages no watch form kept, slowly, "
                                            "and list possible news in the Possible Misses tab.")
        self.missed_check_action.toggled.connect(self.missed_check_changed)
        theme_menu = configuration_menu.addMenu("Theme")
        theme_menu.addActions(self.theme.actions())
        # For radio operators: the radio tabs only (Needs Review, Radio, Map, Events, Live Monitor).
        self.radio_layout_action = configuration_menu.addAction("Radio operator layout")
        self.radio_layout_action.setCheckable(True)
        self.radio_layout_action.setToolTip("Show only the tabs for radio traffic: Needs Review, Radio, Map, Events "
                                            "and Live Monitor")
        self.radio_layout_action.setChecked(self.store.get_setting("ui.radio_layout", "0") == "1")
        self.radio_layout_action.toggled.connect(self.set_radio_layout)
        focus_menu = configuration_menu.addMenu("Focus Regions")
        focus_menu.setToolTipsVisible(True)
        self.no_focus_action = focus_menu.addAction("All of the U.S. (no focus)")
        self.no_focus_action.setCheckable(True)
        self.no_focus_action.setChecked(not focus.has_focus(self.focus_regions))
        self.no_focus_action.triggered.connect(self.clear_focus_regions)
        focus_menu.addSeparator()
        self.focus_actions: list[QAction] = []
        for region in range(1, 11):
            action = focus_menu.addAction(f"Region {region} (MR{region:02d})")
            action.setCheckable(True)
            action.setChecked(region in self.focus_regions)
            action.setData(region)
            action.triggered.connect(self.focus_regions_changed)
            self.focus_actions.append(action)
        focus_menu.addSeparator()
        self.focus_area_action = focus_menu.addAction("Custom Area…")
        self.focus_area_action.setToolTip("Your area of responsibility: a radius around a place")
        self.focus_area_action.setCheckable(True)
        self.focus_area_action.setChecked(focus.AREA is not None)
        self.focus_area_action.triggered.connect(self.choose_focus_area)
        self.clear_area_action = focus_menu.addAction("Clear Custom Area")
        self.clear_area_action.setEnabled(focus.AREA is not None)
        self.clear_area_action.triggered.connect(lambda: self.set_focus_area(None))
        coverage_action = configuration_menu.addAction("Coverage…")
        coverage_action.setToolTip("The parts of the world S2 Watch reports from (tick several, then OK)")
        coverage_action.triggered.connect(self.choose_coverage)
        network_action = configuration_menu.addAction("S2 Watch Network…")
        network_action.setToolTip("Messages between S2 Watch users over S2 Watch's own network (off until you turn "
                                  "it on)")
        network_action.triggered.connect(self.open_network_dialog)
        self.exercise_action = configuration_menu.addAction("Exercise in Progress")
        self.exercise_action.setCheckable(True)
        self.exercise_action.setChecked(self.exercise_in_progress())
        self.exercise_action.setToolTip(
            "On: exercise traffic (EXERCISE EXERCISE EXERCISE, THIS IS A DRILL...) is handled like real news, "
            "marked EXERCISE in lists, events, reports and briefings. Off: it is kept off the news lists.")
        self.exercise_action.toggled.connect(self.exercise_changed)
        configuration_menu.addSeparator()
        # Watch Forms: the page, and a switch for each OSINT source (the same as the page's boxes).
        watch_forms_menu = configuration_menu.addMenu("Watch Forms")
        watch_forms_menu.setToolTipsVisible(True)
        watch_forms_menu.addAction("Edit Watch Forms…").triggered.connect(
            lambda: self.open_settings_dialog(self.watch_forms_dialog))
        watch_forms_menu.addSection("OSINT sources")
        self.osint_actions: dict[str, QAction] = {}
        for name, label in osint_sources.SOURCE_LABELS.items():
            action = watch_forms_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(self.watch_forms_page.osint_boxes[name].isChecked())
            action.setToolTip(f"Fetched every {osint_sources.SCHEDULE.get(name, 30)} min. "
                              "Unchecked: not fetched, and its items leave the map.")
            action.triggered.connect(lambda checked, name=name: self.watch_forms_page.osint_boxes[name].setChecked(checked))
            self.osint_actions[name] = action
        for title, dialog in (
            ("Display…", self.display_dialog),
            ("Sources…", self.sources_dialog),
        ):
            configuration_menu.addAction(title).triggered.connect(
                lambda _checked=False, dialog=dialog: self.open_settings_dialog(dialog)
            )
        configuration_menu.addAction("Reports Folder…").triggered.connect(self.choose_reports_folder)
        configuration_menu.addAction("Briefing Schedule…").triggered.connect(self.choose_briefing_schedule)
        configuration_menu.addSeparator()
        configuration_menu.addAction("Back Up Now").triggered.connect(lambda: self.back_up_database(force=True))
        configuration_menu.addAction("Open Backups Folder").triggered.connect(self.open_backups_folder)
        # A copy of the database each day (kept 14 days); checked hourly for long runs.
        self.backup_finished.connect(self.database_backed_up)
        self._backup_timer = QTimer(self)
        self._backup_timer.timeout.connect(self.back_up_database)
        self._backup_timer.start(60 * 60 * 1000)
        QTimer.singleShot(60_000, self.back_up_database)
        # Reports: the daily work. Tools: the occasional ones.
        reports_menu = self.menuBar().addMenu("Reports")
        reports_menu.addAction("New Briefing…").triggered.connect(self.draft_briefing)
        reports_menu.addAction("New Report from Text…").triggered.connect(self.new_report_from_text)
        self.assess_action = assess_action = reports_menu.addAction("AI Assessment of Selected Event")
        assess_action.setShortcut(QKeySequence("Ctrl+Shift+A"))
        assess_action.setToolTip("What the selected event's reports add up to, by the local AI (Help → Local AI)")
        assess_action.triggered.connect(lambda: self.assess_event_id(self.selected_event_id()))
        reports_menu.addSeparator()
        reports_menu.addAction("Add Intelligence Entry…").triggered.connect(self.add_analyst_entry)
        reports_menu.addAction("Intelligence Entries…").triggered.connect(self.show_analyst_entries)
        reports_menu.addSeparator()
        reports_menu.addAction("Reports Library").triggered.connect(self.show_saved_drafts)
        self._entries_dialog = None
        self._noise_dialog = None
        tools_menu = self.menuBar().addMenu("Tools")
        tools_menu.addAction("Sender Track Records…").triggered.connect(self.show_sender_records)
        tools_menu.addAction("Keyword Noise…").triggered.connect(self.show_keyword_noise)
        tools_menu.addAction("Metrics").triggered.connect(lambda: self.tabs.setCurrentWidget(self.metrics_view))
        tools_menu.addAction("Fetch Missed News (GDELT)…").triggered.connect(self.fetch_missed_news)
        help_menu = self.menuBar().addMenu("Help")
        # Current date/time in the chosen format, top right, with a Local/Zulu switch.
        # Kept on self: PySide doesn't take ownership of a menu-bar corner widget.
        self.clock_corner = QWidget()
        clock_layout = QHBoxLayout(self.clock_corner)
        clock_layout.setContentsMargins(0, 0, 6, 0)
        clock_layout.setSpacing(8)
        self.clock_label = QLabel()
        clock_font = QFont(self.clock_label.font())
        clock_font.setBold(True)
        self.clock_label.setFont(clock_font)
        self.clock_button = QToolButton()
        self.clock_button.setToolTip("Switch all times between Local and Zulu (UTC)")
        self.clock_button.clicked.connect(self.toggle_time_format)
        # EXERCISE · n: shown during an exercise, or when exercise traffic came in lately;
        # a click lists the exercise events.
        self.exercise_label = QToolButton()
        self.exercise_label.setText("EXERCISE")
        self.exercise_label.setStyleSheet(f"QToolButton {{ {EXERCISE_BADGE} }}")
        self.exercise_label.clicked.connect(self.show_exercise_events)
        self.exercise_messages: list = []
        self.exercise_label.setVisible(self.exercise_in_progress())
        self.update_button = UpdateButton(self)
        # The notices: the last 20 status messages, so one missed while away isn't lost.
        self.notices_button = QToolButton()
        self.notices_button.setText("🔔")
        self.notices_button.setToolTip("Recent notices")
        self.notices_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.notices_menu = QMenu(self.notices_button)
        self.notices_menu.aboutToShow.connect(self.fill_notices_menu)
        self.notices_button.setMenu(self.notices_menu)
        self.unread_notices = 0
        clock_layout.addWidget(self.notices_button)
        clock_layout.addWidget(self.update_button)
        clock_layout.addWidget(self.exercise_label)
        clock_layout.addWidget(self.clock_label)
        clock_layout.addWidget(self.clock_button)
        self.menuBar().setCornerWidget(self.clock_corner, Qt.Corner.TopRightCorner)
        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self.update_clock)
        self._clock_timer.start(1000)
        self.update_clock()
        help_action = help_menu.addAction("S2 Watch Help")
        help_action.setShortcut(QKeySequence("F1"))
        help_action.triggered.connect(lambda: self.show_help())
        self._help_dialog = None
        help_menu.addSeparator()
        about_action = help_menu.addAction("About S2 Watch")
        about_action.triggered.connect(self.show_about)
        self.statusBar().addWidget(self.status, 1)

        live_layout = QVBoxLayout()
        live_layout.addWidget(QLabel("Messages matching active watch forms"))
        live_layout.addWidget(self.messages)

        history_layout = QVBoxLayout()
        history_layout.addWidget(QLabel("Search saved messages: every word must appear in the text, the sender's "
                                        "call sign, the watch form or the headline"))
        history_filters = QHBoxLayout()
        history_filters.addWidget(self.history_search, 1)
        history_filters.addWidget(self.history_category)
        history_filters.addWidget(self.history_urgency)
        history_filters.addWidget(self.history_newsworthy)
        history_filters.addWidget(search_history)
        history_layout.addLayout(history_filters)
        self.history_count = QLabel()
        history_layout.addWidget(self.history_count)
        history_layout.addWidget(self.history)
        self.map_filter_menu = QMenu(self)
        filter_action = QWidgetAction(self.map_filter_menu)
        filter_action.setDefaultWidget(self.map_filter_panel)
        self.map_filter_menu.addAction(filter_action)
        self.map_filter_button = QToolButton()
        self.map_filter_button.setText("Map filters")
        self.map_filter_button.setToolTip("Show or hide map filters")
        self.map_filter_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.map_filter_button.setMenu(self.map_filter_menu)
        # The watch period is also on the Map page; this combo mirrors the Sources one.
        self.map_watch_period = QComboBox()
        for index in range(self.review_duration.count()):
            self.map_watch_period.addItem(self.review_duration.itemText(index), self.review_duration.itemData(index))
        self.map_watch_period.setCurrentIndex(self.review_duration.currentIndex())
        self.map_watch_period.setToolTip("How far back to review feeder data for reports")
        self.map_watch_period.currentIndexChanged.connect(self.review_duration.setCurrentIndex)
        map_toolbar = QHBoxLayout()
        map_toolbar.addWidget(self.map_filter_button)
        map_toolbar.addSpacing(16)
        map_toolbar.addWidget(QLabel("Watch period:"))
        map_toolbar.addWidget(self.map_watch_period)
        map_toolbar.addSpacing(16)
        self.map_us_button = QPushButton("United States")
        self.map_us_button.setToolTip("Center the map on the United States")
        self.map_us_button.clicked.connect(self.map_view.show_united_states)
        self.map_world_button = QPushButton("World")
        self.map_world_button.setToolTip("Zoom the map out to the whole world")
        self.map_world_button.clicked.connect(self.map_view.show_world)
        map_toolbar.addWidget(self.map_us_button)
        map_toolbar.addWidget(self.map_world_button)
        map_toolbar.addStretch(1)
        map_briefing = QPushButton("Draft briefing…")
        map_briefing.setToolTip("Draft a MAGNET S2 briefing: choose the period (since the last briefing by default) "
                                "and the events")
        map_briefing.clicked.connect(self.draft_briefing)
        map_toolbar.addWidget(map_briefing)
        map_layout = QVBoxLayout()
        map_layout.addLayout(map_toolbar)
        self.map_view.setMinimumHeight(150)
        # Under the map: events (the default) or individual reports, switchable.
        self.map_events = EventsTable(self.format_display_time, store=self.store, state_key="events.map.header")
        self.map_events.empty_text = ("No events in the watch period yet. Widen the watch period above, or turn on a "
                                      "watch form under Configuration → Watch Forms so reports are kept.")
        self.map_events.menu_requested.connect(self.show_event_menu)
        self.map_events.activated.connect(self.show_event_id_on_map)
        self.event_actions: list[QAction] = []
        for status, label, key in self.STATUS_ACTIONS:
            action = QAction(label, self.map_events)
            action.setShortcut(QKeySequence(key))
            action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
            action.triggered.connect(lambda _checked=False, status=status: self.mark_reports(
                self.selected_event_reports(), status))
            self.map_events.addAction(action)
            self.event_actions.append(action)
        # Beside the events list: what the selected event is about.
        self.map_event_detail = EventDetail(self.store, self.format_display_time)
        self.connect_event_detail(self.map_event_detail)
        self.map_events.itemSelectionChanged.connect(lambda: self.map_event_detail.show_selection(
            next((self.map_events.event_by_id(event_id) for event_id in self.map_events.selected_events()), None)))
        self.map_events_page = QSplitter(Qt.Orientation.Horizontal)
        self.map_events_page.addWidget(self.map_events)
        self.map_events_page.addWidget(self.map_event_detail)
        self.map_events_page.setStretchFactor(0, 3)
        self.map_events_page.setStretchFactor(1, 2)
        saved_split = self.store.get_setting("events.map.split", "")
        if saved_split:
            self.map_events_page.restoreState(QByteArray.fromBase64(saved_split.encode()))
        self.map_events_page.splitterMoved.connect(lambda *_: self.store.set_setting(
            "events.map.split", bytes(self.map_events_page.saveState().toBase64()).decode()))
        self.news_stack = QStackedWidget()
        self.news_stack.addWidget(self.map_events_page)
        self.news_stack.addWidget(self.analysis)
        self.news_mode_buttons = {}
        switch_row = QHBoxLayout()
        self.news_label = QLabel()
        switch_row.addWidget(self.news_label, 1)
        self.news_search = search_box("Search events and reports", self.search_news)
        self.news_search.setToolTip("Every word must appear: in an event's title, sources, labels or its reports' "
                                    "full text, or in a report's text and columns. Shows every match.")
        switch_row.addWidget(self.news_search)
        self.news_found = QLabel()
        switch_row.addWidget(self.news_found)
        switch_row.addWidget(QLabel("Show:"))
        mode_group = QButtonGroup(self)
        mode_group.setExclusive(True)
        for mode, label, tip in (("events", "Events", "Reports grouped by the happening they describe"),
                                 ("reports", "Reports", "Every newsworthy report on its own (labels, follow-ups)")):
            button = QToolButton()
            button.setText(label)
            button.setToolTip(tip)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, mode=mode: self.set_news_mode(mode))
            mode_group.addButton(button)
            switch_row.addWidget(button)
            self.news_mode_buttons[mode] = button
        # Radio only: events and reports heard on the radio (any radio source), not news alone.
        self.news_radio_only = QCheckBox("Radio only")
        self.news_radio_only.setToolTip("Only events and reports a radio source sent (JS8Call, Commstat, MagCommstat, "
                                        "VarAC, FLMSG, APRS…), not those from news and official feeds alone")
        self.news_radio_only.setChecked(self.store.get_setting("news.radio_only", "0") == "1")
        self.news_radio_only.toggled.connect(self.news_radio_only_changed)
        switch_row.addWidget(self.news_radio_only)
        self.news_mode = self.store.get_setting("map.table", "events")
        if self.news_mode not in self.news_mode_buttons:
            self.news_mode = "events"
        self.news_mode_buttons[self.news_mode].setChecked(True)
        self.news_stack.setCurrentWidget(self.map_events_page if self.news_mode == "events" else self.analysis)
        self.update_news_label()
        # The map and the table under it share the page; drag the handle between them to resize.
        table_pane = QWidget()
        table_layout = QVBoxLayout(table_pane)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_layout.addLayout(switch_row)
        table_layout.addWidget(self.news_stack, 1)
        table_pane.setMinimumHeight(120)
        self.map_split = GripSplitter(Qt.Orientation.Vertical)
        self.map_split.setChildrenCollapsible(False)
        self.map_split.addWidget(self.map_view)
        self.map_split.addWidget(table_pane)
        self.map_split.setStretchFactor(0, 3)
        self.map_split.setStretchFactor(1, 2)
        self.map_split.setSizes([600, 400])
        saved_map_split = self.store.get_setting("map.split", "")
        if saved_map_split:
            self.map_split.restoreState(QByteArray.fromBase64(saved_map_split.encode()))
        self.map_split.splitterMoved.connect(lambda *_: self.store.set_setting(
            "map.split", bytes(self.map_split.saveState().toBase64()).decode()))
        map_layout.addWidget(self.map_split, 1)
        # New reports arrive in bursts; the events list refreshes once a burst settles.
        self._map_events_timer = QTimer(self)
        self._map_events_timer.setSingleShot(True)
        self._map_events_timer.setInterval(1000)
        self._map_events_timer.timeout.connect(self.refresh_map_events)

        tabs = QTabWidget()
        for title, tab_layout in (
            ("Map", map_layout),
            ("Live Monitor", live_layout),
            ("History", history_layout),
        ):
            tab = QWidget()
            tab.setLayout(tab_layout)
            tab.setObjectName(title)
            tabs.addTab(tab, title)
            if title == "Map":
                self.map_tab = tab
        # Events: reports (radio and official) grouped by the happening they describe.
        self.events_view = EventsView(self.store, self.format_display_time)
        self.events_view.refreshed.connect(lambda: self.update_exercise_marker()
                                           if hasattr(self, "exercise_label") else None)   # it counts this tab's events
        self.events_view.show_on_map.connect(self.show_event_on_map)
        self.events_view.draft_briefing.connect(self.draft_briefing)
        self.connect_event_detail(self.events_view.detail)
        self.events_view.table.menu_requested.connect(self.show_event_menu)
        tabs.insertTab(1, self.events_view, "Events")
        self.misses_view = MissesView(self.store, self.format_display_time,
                                      watch_hours=lambda: int(self.review_duration.currentData()))
        self.misses_view.add_requested.connect(self.add_missed_report)
        self.misses_view.decisions_changed.connect(self.update_model_examples)
        self.misses_view.count_changed.connect(
            lambda count: (tabs.setTabText(tabs.indexOf(self.misses_view),
                                           f"Possible Misses ({count})" if count else "Possible Misses"),
                           self.review_data_changed()))
        tabs.insertTab(2, self.misses_view, "Possible Misses")
        # Reports: every follow-up and briefing drafted here, with its files.
        self.reports_view = ReportsView(self.store, self.format_display_time, js8=self._s2_js8)
        self.reports_view.open_requested.connect(self.open_saved_draft)
        self.reports_view.event_requested.connect(self.open_event)
        self.reports_view.draft_briefing.connect(self.draft_briefing)
        self.reports_view.new_from_text.connect(self.new_report_from_text)
        self.reports_view.changed.connect(self.drafts_changed)
        tabs.insertTab(3, self.reports_view, "Reports")
        self.metrics_view = MetricsView(self.store)
        tabs.addTab(self.metrics_view, "Metrics")
        # Needs Review, the first tab: everything waiting on the operator.
        self.alerted_events: list[int] = []        # events a desktop alert was raised for (this session)
        self.review_view = ReviewView(self.review_items, self.situation_html, self.format_display_time,
                                      store=self.store)
        self.review_view.act.connect(self.review_act)
        self.review_view.draft_briefing.connect(self.draft_briefing)
        self.review_view.count_changed.connect(
            lambda count: tabs.setTabText(tabs.indexOf(self.review_view),
                                          f"Needs Review ({count})" if count else "Needs Review"))
        tabs.insertTab(0, self.review_view, "Needs Review")
        # Radio: the watch period's radio traffic as an operator reads it.
        self.radio_view = RadioView(self.store, self.format_display_time,
                                    lambda: watch_start(int(self.review_duration.currentData())))
        self.radio_view.open_item.connect(self.open_radio_item)
        self.radio_view.count_changed.connect(
            lambda count: tabs.setTabText(tabs.indexOf(self.radio_view), f"Radio ({count})" if count else "Radio"))
        tabs.insertTab(1, self.radio_view, "Radio")
        self.radio_view.data_changed()          # loads once the window is up
        for widget, name in ((self.review_view, "Needs Review"), (self.radio_view, "Radio"), (self.events_view, "Events"),
                             (self.misses_view, "Possible Misses"), (self.reports_view, "Reports"),
                             (self.metrics_view, "Metrics")):
            widget.setObjectName(name)
        # Messages: S2 Watch's own network, between its users. Shown while the network is on.
        self.network = NetworkService(self.database_path, self.store.get_setting, self.store.set_setting,
                                      lambda: self.store.get_setting("operator.callsign", ""), self)
        self._network_dialog = None
        self.messages_view = MessagesView(self.network, self.format_display_time)
        self.messages_view.setObjectName("Messages")
        self.messages_view.settings_requested.connect(self.open_network_dialog)
        self.messages_view.unread_changed.connect(
            lambda count: tabs.setTabText(tabs.indexOf(self.messages_view),
                                          f"Messages ({count})" if count else "Messages"))
        tabs.addTab(self.messages_view, "Messages")
        self.network.state_changed.connect(lambda _state: self.update_messages_tab())
        self.network.arrived.connect(self.network_messages_arrived)
        self.tabs = tabs
        self.update_messages_tab()
        QTimer.singleShot(3000, self.network.start)
        self.set_radio_layout(self.radio_layout_action.isChecked())
        # The tab open last time, by name (Needs Review first time, and after 0.57.0's new tabs).
        saved_tab = self.store.get_setting("ui.tab.name", "Needs Review")
        found = next((index for index in range(tabs.count()) if tabs.widget(index).objectName() == saved_tab), 0)
        tabs.setCurrentIndex(found)
        tabs.currentChanged.connect(
            lambda index: self.store.set_setting("ui.tab.name", tabs.widget(index).objectName()))
        container = QWidget()
        container_layout = QVBoxLayout(container)
        container_layout.addWidget(tabs)
        self.setCentralWidget(container)
        self.tray = QSystemTrayIcon(self)
        self.tray.setToolTip("S2 Watch")
        self.tray.setIcon(app_icon())
        tray_menu = QMenu(self)
        show_action = tray_menu.addAction("Show S2 Watch")
        show_action.triggered.connect(self.show_from_tray)
        tray_menu.addSeparator()
        quit_action = tray_menu.addAction("Quit")
        quit_action.triggered.connect(self.quit_from_tray)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self.tray_activated)
        self.tray.messageClicked.connect(self.alert_clicked)
        self.tray.show()
        self.adapter: JS8CallTcpAdapter | None = None
        self.magcommstat_adapter: MagCommstatSQLiteAdapter | None = None
        self.commstat_adapter: CommstatSQLiteAdapter | None = None
        self.flmsg_adapter: FLMSGFileAdapter | None = None
        self.superspotter_adapter: JS8SuperSpotterSQLiteAdapter | None = None
        self.varac_adapter: VarACSQLiteAdapter | None = None
        self.osint_adapter: OsintAdapter | None = None
        # Reading, matching, analysis and locating run on a background thread.
        self._monitor_forms: list[WatchForm] = []
        self._analyzer: NewsAnalyzer | None = None
        self._worker_thread = QThread(self)
        self._worker = MonitorWorker(str(database_path))
        self._worker.moveToThread(self._worker_thread)
        # Reads the radio traffic no watch form kept, in the background (Ollama mode only).
        self.missed_scanner = MissedNewsScanner(str(database_path), self)
        self._worker.unmatched_sink = self.missed_scanner.offer
        self._worker_thread.started.connect(self._worker.start)
        self.worker_config.connect(self._worker.configure)
        self._worker.batch_ready.connect(self.handle_batch)
        self._worker.coverage_ready.connect(self.map_view.set_coverage)
        self._worker.coverage_ready.connect(self.coverage_updated)
        self.map_view.engine_restarted.connect(lambda text: self.notify(text, 60_000))
        self._worker.events_changed.connect(self.events_data_changed)
        self._worker_thread.start()
        self.refresh_forms()
        self.search_history()
        self.configure_geocoder()
        self.map_filters_changed()
        self.map_legend_changed()
        self.map_radar_changed()
        for overlay in self.map_overlay_filters:
            self.map_overlay_changed(overlay)
        self.apply_focus(fit_map=True)
        self.nws_poller.set_enabled(True)
        self.missed_scanner.found.connect(self.misses_view.refresh)
        self.missed_scanner.progress.connect(self.missed_progress)
        self.misses_view.refresh()
        self.misses_view.show_progress(0, 0)
        self.review_view.refresh()
        self.configure_missed_check()
        self.restore_window_state()
        self.map_regions_changed()
        self.map_online_tiles_changed()
        self.connect_js8call()
        self._briefing_timer = QTimer(self)
        self._briefing_timer.timeout.connect(self.check_scheduled_briefing)
        self._briefing_timer.start(60_000)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(1000)
        self.poll()

    def create_choice_group(self, choices, selected: str, on_change) -> QActionGroup:
        group = QActionGroup(self)
        group.setExclusive(True)
        for label, value in choices:
            action = group.addAction(label)
            action.setData(value)
            action.setCheckable(True)
            action.setChecked(value == selected)
        if group.checkedAction() is None:
            group.actions()[0].setChecked(True)
        group.triggered.connect(lambda _action: on_change())
        return group

    def create_settings_dialog(self, title: str, layout) -> QDialog:
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog_layout = QVBoxLayout(dialog)
        dialog_layout.addLayout(layout)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.close)
        dialog_layout.addWidget(buttons)
        return dialog

    def open_settings_dialog(self, dialog: QDialog) -> None:
        if dialog is getattr(self, "sources_dialog", None):     # a draft window may have changed it since
            self.operator_callsign.setText(self.store.get_setting("operator.callsign", "").strip().upper())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def back_up_database(self, force: bool = False) -> None:
        back_up_in_background(self.database_path, self.backup_finished.emit, force=force)

    def database_backed_up(self, path, error) -> None:
        if error is not None:
            self.notify(f"Database backup failed: {error}", 15000)
        elif path is not None:
            self.notify(f"Database backed up to {path}", 8000)

    def open_backups_folder(self) -> None:
        folder = backup_folder(self.database_path)
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            "About S2 Watch",
            "<h3>S2 Watch</h3>"
            f"<p><b>Version:</b> {APP_VERSION}</p>"
            "<p>Created by <b>N1ROG</b>.</p>"
            "<p>S2 Watch monitors messages from radio communication "
            "applications, applies configurable watch forms, identifies "
            "potentially newsworthy reports, and displays messages and "
            "locations in one place.</p>"
            f"<p><b>Source code:</b> <a href='{REPOSITORY_URL}'>{REPOSITORY_URL}</a></p>",
        )

    def operator_callsign_changed(self) -> None:
        callsign = self.operator_callsign.text().strip().upper()
        self.operator_callsign.setText(callsign)
        if callsign != self.store.get_setting("operator.callsign", ""):
            self.store.set_setting("operator.callsign", callsign)
            self.notify(f"Call sign set to {callsign}" if callsign else "Call sign cleared")

    def connect_js8call(self) -> None:
        self.operator_callsign_changed()
        self.store.set_setting("js8call.host", self.host.text().strip())
        self.store.set_setting("js8call.port", str(self.port.value()))
        self.store.set_setting("magcommstat.database", self.magcommstat_path.text().strip())
        self.store.set_setting("commstat.database", self.commstat_path.text().strip())
        self.store.set_setting("flmsg.directory", self.flmsg_path.text().strip())
        self.store.set_setting("js8superspotter.database", self.superspotter_path.text().strip())
        self.store.set_setting("varac.database", self.varac_path.text().strip())
        self.create_adapters()
        self.rebuild_monitor()
        self.update_application_status()

    def create_adapters(self) -> None:
        # Fresh adapters read the whole review window again; the polling thread closes
        # the replaced ones once it switches to these.
        self.adapter = JS8CallTcpAdapter(self.host.text().strip(), self.port.value())
        lookback = timedelta(hours=int(self.review_duration.currentData()))
        self.magcommstat_adapter = MagCommstatSQLiteAdapter(self.magcommstat_path.text().strip(), lookback)
        self.commstat_adapter = CommstatSQLiteAdapter(self.commstat_path.text().strip(), lookback)
        self.flmsg_adapter = FLMSGFileAdapter(self.flmsg_path.text().strip(), lookback)
        self.superspotter_adapter = JS8SuperSpotterSQLiteAdapter(self.superspotter_path.text().strip(), lookback)
        self.varac_adapter = VarACSQLiteAdapter(self.varac_path.text().strip(), lookback)
        self.aprs_adapter = (AprsIsAdapter(login=self.store.get_setting("aprs.login", ""))
                             if self.store.get_setting("aprs.enabled", "0") == "1" else None)
        self.analyst_adapter = AnalystAdapter(self.store.analyst_entries(datetime.now(timezone.utc) - lookback))
        enabled = self.enabled_osint_sources()
        self.osint_adapter = OsintAdapter(lookback, {name: fetch for name, fetch in osint_sources.FETCHERS.items()
                                                     if name in enabled})

    def aprs_settings_changed(self) -> None:
        enabled, login = self.aprs_enabled.isChecked(), self.aprs_login.text().strip().upper()
        if (("1" if enabled else "0"), login) == (self.store.get_setting("aprs.enabled", "0"),
                                                   self.store.get_setting("aprs.login", "")):
            return
        self.store.set_setting("aprs.enabled", "1" if enabled else "0")
        self.store.set_setting("aprs.login", login)
        self.rescan_sources()

    def firms_key_changed(self) -> None:
        key = self.firms_key.text().strip()
        if key == self.store.get_setting("osint.firms_key", ""):
            return
        self.store.set_setting("osint.firms_key", key)
        osint_more.set_firms_key(key)
        osint_sources.forget("firms")
        if key and "firms" not in self.enabled_osint_sources():
            self.watch_forms_page.osint_boxes["firms"].setChecked(True)   # a key means: use it
        else:
            self.rescan_sources()

    def enabled_osint_sources(self) -> set[str]:
        return {name for name in osint_sources.FETCHERS
                if self.store.get_setting(f"osint.source.{name}", "0" if name in osint_sources.DEFAULT_OFF else "1") == "1"}

    def osint_source_toggled(self, name: str, enabled: bool) -> None:
        self.store.set_setting(f"osint.source.{name}", "1" if enabled else "0")
        if name in getattr(self, "osint_actions", {}):
            self.osint_actions[name].setChecked(enabled)     # the menu shows the page's choice
        if not enabled:
            osint_sources.forget(name)      # off the map and out of the confirmations at once
            self.refresh_official()
        self.rescan_sources()               # a fresh OSINT adapter with the chosen sources
        self.update_osint_status()

    def update_osint_status(self) -> None:
        errors = getattr(self.osint_adapter, "errors", {}) or {}
        status = {}
        for name in osint_sources.FETCHERS:
            if name in errors:
                status[name] = f"failing: {errors[name]}"
            elif (updated := osint_sources.last_updated(name)) is not None:
                status[name] = f"updated {self.format_display_time(updated)}"
        self.watch_forms_page.set_osint_status(status)

    def rescan_sources(self) -> None:
        """Apply the current watch forms to the whole review window, not just new traffic.

        Each application's backlog is only read once per set of adapters, so without this a
        form enabled after another one never sees the backlog.
        """
        if not self.adapter:
            self.rebuild_monitor()
            return
        self._worker.request_stop()
        self.messages.setRowCount(0)
        self.analysis.setRowCount(0)
        self._report_items.clear()
        self.map_view.clear_locations()
        self.create_adapters()
        self.rebuild_monitor()

    def review_duration_changed(self) -> None:
        self.store.set_setting("review.hours", str(self.review_duration.currentData()))
        if hasattr(self, "map_events"):
            self.refresh_map_events()
        if hasattr(self, "map_watch_period"):
            self.map_watch_period.blockSignals(True)
            self.map_watch_period.setCurrentIndex(self.review_duration.currentIndex())
            self.map_watch_period.blockSignals(False)
        self.update_news_label()
        self.messages.setRowCount(0)
        self.analysis.setRowCount(0)
        self._report_items.clear()
        self.map_view.clear_locations()
        self.connect_js8call()
        if hasattr(self, "misses_view"):
            self.misses_view.refresh()      # it lists the watch period's misses: refresh it now, not on the next click
        if hasattr(self, "radio_view"):
            self.radio_view.refresh()

    def map_rendering_changed(self, software: bool) -> None:
        self.store.set_setting("map.rendering", "software" if software else "hardware")
        QMessageBox.information(self, "Map rendering",
                                "The map will use " + ("software" if software else "graphics-card")
                                + " rendering the next time S2 Watch starts. Quit and start S2 Watch to apply it.")

    def time_zone_changed(self) -> None:
        self.store.set_setting("display.time_zone", str(self.time_zone.currentData()))
        self.refresh_display_times()
        self.update_clock()

    def toggle_time_format(self) -> None:
        self.time_zone.setCurrentIndex(self.time_zone.findData("local" if self.time_zone.currentData() == "utc" else "utc"))

    def update_clock(self) -> None:
        if not hasattr(self, "clock_label"):
            return
        zulu = self.time_zone.currentData() == "utc"
        now = datetime.now(timezone.utc) if zulu else datetime.now().astimezone()
        zone = "Z" if zulu else f"L ({now.tzname()})"
        self.clock_label.setText(f"{now:%a %b-%d-%y %H:%M:%S} {zone}")
        self.clock_button.setText("Show Local" if zulu else "Show Zulu")

    def news_rows_changed(self, value: int) -> None:
        self.store.set_setting("news.rows", str(value))
        self.apply_news_rows_limit()
        self.map_events.apply_limit(value)

    # -- events under the map ------------------------------------------------------------

    def set_news_mode(self, mode: str) -> None:
        self.news_mode = mode
        self.store.set_setting("map.table", mode)
        self.news_mode_buttons[mode].setChecked(True)
        self.news_stack.setCurrentWidget(self.map_events_page if mode == "events" else self.analysis)
        self.update_news_label()
        if hasattr(self, "news_search") and self.news_search.text().strip():
            self.search_news(self.news_search.text())
        if mode == "events":
            self.refresh_map_events()

    def events_data_changed(self) -> None:
        self._map_events_timer.start()
        self.events_view.data_changed()
        self.review_data_changed()

    RADIO_LAYOUT_HIDES = ("History", "Possible Misses", "Reports", "Metrics")

    def set_radio_layout(self, on: bool) -> None:
        """The radio operator layout hides the tabs about news and reporting; nothing is lost."""
        self.store.set_setting("ui.radio_layout", "1" if on else "0")
        if not hasattr(self, "tabs"):
            return
        for index in range(self.tabs.count()):
            if self.tabs.widget(index).objectName() in self.RADIO_LAYOUT_HIDES:
                self.tabs.setTabVisible(index, not on)
        if on and not self.tabs.isTabVisible(self.tabs.currentIndex()):
            self.tabs.setCurrentWidget(self.radio_view)

    def news_radio_only_changed(self, on: bool) -> None:
        self.store.set_setting("news.radio_only", "1" if on else "0")
        self.refresh_map_events()
        self.apply_news_rows_limit()

    def refresh_map_events(self) -> None:
        since = datetime.now(timezone.utc) - timedelta(hours=int(self.review_duration.currentData()))
        radio_only = hasattr(self, "news_radio_only") and self.news_radio_only.isChecked()
        self.map_events.set_events([event for event in self.store.events_since(since) if world.event_covered(event)
                                    and not self.map_filter_hides(event.sources, event.category)
                                    and (not radio_only or any(source != "OSINT" for source in event.sources))
                                    and (event.exercise is False or self.exercise_in_progress())],
                                   self.focus_regions, limit=self.news_rows.value())

    def selected_event_reports(self) -> list[int]:
        return [report["report_id"] for event_id in self.map_events.selected_events()
                for report in self.store.event_reports(event_id)]

    def show_event_menu(self, event_ids: list[int], position) -> None:
        reports = {event_id: self.store.event_reports(event_id) for event_id in event_ids}
        report_ids = [report["report_id"] for items in reports.values() for report in items]
        menu = QMenu(self)
        heading = menu.addAction(f"{len(event_ids)} event{'s' if len(event_ids) != 1 else ''} "
                                 f"({len(report_ids)} report{'s' if len(report_ids) != 1 else ''}) selected")
        heading.setEnabled(False)
        mark = menu.addMenu("Mark all its reports as")
        for status, label, _key in self.STATUS_ACTIONS:
            mark.addAction(label).triggered.connect(
                lambda _checked=False, status=status: self.mark_reports(report_ids, status))
        menu.addAction("Edit note…").triggered.connect(lambda: self.edit_note(report_ids))
        single = len(event_ids) == 1
        if single:
            items = reports[event_ids[0]]
            assess = menu.addAction("AI assessment")
            assess.setEnabled(bool(items))
            assess.triggered.connect(lambda: self.assess_event_id(event_ids[0]))
            draft = menu.addAction("Draft follow-up report…")
            draft.setEnabled(bool(items))
            draft.triggered.connect(lambda: self.draft_followup_for_event(event_ids[0]))
            menu.addAction("Show on map").triggered.connect(lambda: self.show_event_id_on_map(event_ids[0]))
            chosen = self.map_events.event_by_id(event_ids[0]) or self.events_view.table.event_by_id(event_ids[0])
            if chosen is not None and chosen.closed_at is not None:
                menu.addAction("Reopen event").triggered.connect(lambda: self.reopen_event(event_ids[0]))
            else:
                menu.addAction("Close event…").triggered.connect(lambda: self.close_event(event_ids[0]))
            menu.addAction("Open in Events tab").triggered.connect(
                lambda: (self.tabs.setCurrentWidget(self.events_view), self.events_view.table.select_event(event_ids[0])))
        menu.addAction("Show its reports").triggered.connect(lambda: self.show_reports(report_ids))
        if single:
            menu.addAction("Copy research packet").triggered.connect(lambda: self.copy_research_packet(event_ids[0]))
        menu.exec(position)

    def new_report_from_text(self, *_args, text: str = "", show: bool = True):
        """A report written elsewhere (a Claude research conversation...), pasted in: Save writes its
        FLMSG, JS8Call, Word and web-page versions and lists it in the Reports tab. It is linked to
        the event of the last research packet copied. The dialog (shown unless ``show`` is False)."""
        event_id, event_title = getattr(self, "packet_event", (None, ""))
        dialog = FollowUpDialog(
            None, self.store, self, ollama=None, text=text, js8=self._s2_js8,
            title="New report" + (f" — {event_title}" if event_title else "") + ": paste the finished report",
            file_prefix="MAGNET_S2", callsign=self.store.get_setting("operator.callsign", ""), export=True,
            draft_kind="report", event_id=event_id)
        dialog.mark.setVisible(False)
        dialog.full.setPlaceholderText("Paste the finished report here (Markdown is fine: # headings, **bold**, "
                                       "- lists, | tables |). Save writes every format to the reports folder.")
        if show:
            dialog.exec()
            self.drafts_changed()
        return dialog

    def copy_research_packet(self, event_id: int) -> str:
        """Copy the event's research packet to paste into a research conversation; a report pasted
        back (Reports → New Report from Text…) is linked to this event. The packet."""
        from s2_watch import __version__
        from s2_watch.research_packet import research_packet

        event = self.store.event_by_id(event_id)
        if event is None:
            return ""
        reports = self.store.event_reports(event_id)
        text = research_packet(event, reports, concern=self.event_concern(event),
                               assessment=self.store.accepted_assessment(event_id),
                               callsign=self.store.get_setting("operator.callsign", ""), version=__version__)
        QApplication.clipboard().setText(text)
        self.packet_event = (event_id, event.title)
        self.notify(f"Research packet copied: {event.title}, {len(reports)} report{'s' if len(reports) != 1 else ''}. "
                    "Paste it into your research conversation.", 10_000, event_id=event_id)
        return text

    def selected_event_id(self) -> int | None:
        """The event selected in the Events tab (when shown) or in the list under the map."""
        table = self.events_view.table if self.tabs.currentWidget() is self.events_view else self.map_events
        return next(iter(table.selected_events()), None)

    def assess_event_id(self, event_id: int | None) -> None:
        """Assess (Ollama) an event: shown in the details beside its list, the assessment appears there."""
        if event_id is None:
            self.notify("Select an event first, then Reports → AI Assessment of Selected Event", 10_000)
            return
        if self.tabs.currentWidget() is self.events_view:
            table, detail = self.events_view.table, self.events_view.detail
        else:
            self.set_news_mode("events")
            table, detail = self.map_events, self.map_event_detail
        if detail.current is None or detail.current.event_id != event_id:
            table.select_event(event_id)
        if detail.current is not None and detail.current.event_id == event_id:
            detail.assess()
        else:
            self.notify("That event isn't in the list: widen the watch period or the Events period",
                                         10_000)

    def notify(self, text: str, timeout_ms: int = 10_000, event_id: int | None = None) -> None:
        """A status-bar notice, also kept in the notices list (the bell, Needs Review) so it
        isn't lost; ``event_id``: the event it is about (the notice opens it)."""
        self.statusBar().showMessage(text, timeout_ms)
        self.notices.insert(0, (datetime.now(timezone.utc), text, event_id))
        del self.notices[self.NOTICES_KEPT:]
        self.unread_notices = min(self.NOTICES_KEPT, getattr(self, "unread_notices", 0) + 1)
        self.notices_changed()

    def notices_changed(self) -> None:
        """The notices list changed (Needs Review and the bell show it)."""
        button = getattr(self, "notices_button", None)
        if button is not None:
            button.setText(f"🔔 {self.unread_notices}" if self.unread_notices else "🔔")
        review = getattr(self, "review_view", None)
        if review is not None:
            review.set_notices(self.notices, self.format_display_time)

    def fill_notices_menu(self) -> None:
        self.notices_menu.clear()
        if not self.notices:
            self.notices_menu.addAction("No notices yet").setEnabled(False)
        for when, text, event_id in self.notices:
            action = self.notices_menu.addAction(f"{self.format_display_time(when)}  {text}")
            if event_id is not None:
                action.setToolTip("Open the event")
                action.triggered.connect(lambda _checked=False, event_id=event_id: self.open_event(event_id))
        self.unread_notices = 0
        self.notices_changed()
    def show_help(self, topic: str = "") -> None:
        """Help → S2 Watch Help (F1): one window, brought forward if already open."""
        if self._help_dialog is None:
            self._help_dialog = HelpDialog(self)
        if topic:
            self._help_dialog.show_topic(topic)
        self._help_dialog.show()
        self._help_dialog.raise_()
        self._help_dialog.activateWindow()

    def coverage_updated(self, cells: list[dict]) -> None:
        self.coverage_cells = cells

    def quiet_near_event(self, event) -> list[dict]:
        """Grid squares near an open event whose stations have gone quiet."""
        gazetteer = self._official_resolver.gazetteer
        return quiet_near(event, getattr(self, "coverage_cells", []), datetime.now(timezone.utc),
                          lambda lat, lon: gazetteer.locate_point(lat, lon)[1])

    def update_exercise_marker(self, events=None, digest_of=None) -> None:
        """The EXERCISE marker by the clock, shown only during an exercise: how many exercise
        events the Events tab holds (its period and filters), the ones a click lists. Outside an
        exercise its traffic is hidden everywhere but Live Monitor and History, and so is this.
        ``events``, ``digest_of``: unused, kept for callers."""
        on = self.exercise_in_progress()
        self.map_view.set_show_exercise(on)
        now = datetime.now(timezone.utc)
        self.exercise_messages = self.store.exercise_messages(
            now - timedelta(hours=int(self.review_duration.currentData()))) if on else []
        drills = self.events_view.exercise_events() if on else []
        count, messages = len(drills), len(self.exercise_messages)
        text = f"EXERCISE · {count}" if count else "EXERCISE"
        changed = text != self.exercise_label.text()
        self.exercise_label.setText(text)
        self.exercise_label.setToolTip(
            "Exercise in progress: exercise traffic is handled as news, marked in purple. "
            + (f"{count} exercise event{'s' if count != 1 else ''} in the Events tab "
               f"({self.events_view.filter_description()}): click to list {'them' if count != 1 else 'it'}. "
               if count else "No exercise events in the Events tab's period. ")
            + (f"{messages} exercise message{'s' if messages != 1 else ''} in the watch period: a digest's items are "
               "separate events, and a test with nothing to report has none." if messages else ""))
        if changed or on == self.exercise_label.isHidden():
            self.exercise_label.setVisible(on)
            self.clock_corner.adjustSize()      # the menu bar keeps the corner's old size otherwise
            self.menuBar().setCornerWidget(self.clock_corner, Qt.Corner.TopRightCorner)

    def exercise_received(self, processed, report) -> None:
        """New exercise traffic during an exercise: a notice (kept under the bell). Outside one
        it is hidden, so it isn't announced."""
        if not self.exercise_in_progress():
            return
        sender = processed.message.fields.get("sender") or processed.message.source_application
        summary = processed.result.summary if processed.result else " ".join(processed.message.raw_content.split())[:80]
        event_id = self.store.event_of_report(report.report_id) if report is not None else None
        self.notify(f"Exercise traffic from {sender}: {summary}", 15000, event_id=event_id)
        self.review_data_changed()

    def show_exercise_events(self, event_ids=None) -> None:
        """The Events tab showing only exercise events (``event_ids``: these selected)."""
        self.tabs.setCurrentWidget(self.events_view)
        self.events_view.exercise_only.setChecked(True)
        ids = list(event_ids) if event_ids else [event.event_id for event in self.events_view.exercise_events()]
        table = self.events_view.table
        if len(ids) == 1:
            self.open_event(ids[0])
        elif event_ids:
            table.clearSelection()
            for event_id in ids:
                table.select_event(event_id, clear=False, scroll=event_id == ids[0])

    def event_concern(self, event):
        accepted = self.store.accepted_assessment(event.event_id)
        return concern(event, datetime.now(timezone.utc), self.focus_regions, accepted.trend if accepted else "")

    def connect_event_detail(self, detail: EventDetail) -> None:
        detail.quiet_for = self.quiet_near_event
        detail.concern_for = self.event_concern
        detail.assessment_brief = self.event_assessment_brief
        detail.discussion_brief = self.event_discussion_brief
        detail.ollama_settings = self.ollama_settings
        detail.assessment_changed.connect(lambda _event_id: (self.refresh_map_events(), self.events_view.refresh(),
                                                             self.review_data_changed()))
        detail.assessment_ready.connect(self.assessment_ready)
        detail.show_on_map.connect(self.show_event_id_on_map)
        detail.draft_followup.connect(self.draft_followup_for_event)
        detail.mark.connect(lambda event_id, status: self.mark_reports(self.event_report_ids(event_id), status))
        detail.edit_note.connect(lambda event_id: self.edit_note(self.event_report_ids(event_id)))
        detail.show_reports.connect(lambda event_id: self.show_reports(self.event_report_ids(event_id)))
        detail.research_packet.connect(self.copy_research_packet)
        detail.open_report.connect(lambda report_id: self.open_message_window(report_id=report_id))
        detail.close_requested.connect(self.close_event)
        detail.fix_location.connect(self.fix_report_location)
        detail.reopen_requested.connect(self.reopen_event)

    def fix_report_location(self, report_id: int) -> None:
        found = self.store.report_first_message(report_id)
        if found is None:
            return
        message = found[0]
        resolver = LocationResolver()
        resolver.set_corrections(self.store.place_corrections())
        current = next(iter(resolver.resolve(message)), None)
        geocoder = NominatimGeocoder(self.store.get_geocode, self.store.set_geocode)
        dialog = FixLocationDialog(message, current, resolver, geocoder.geocode, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.location is None:
            return
        phrase = dialog.correction_key()
        if phrase:
            self.store.save_place_correction(phrase, dialog.location)
        elif not self.store.save_report_place_correction(report_id, dialog.location):
            self.store.save_place_correction(f"#msg:{message_hash(message)}", dialog.location)
        self.store.correct_report_location(report_id, dialog.location)
        self.rescan_sources()        # markers move; remembered phrases apply to every message
        self.event_states_changed()

    def close_event(self, event_id: int) -> None:
        reason, accepted = QInputDialog.getText(
            self, "Close event", "Why is it over? (optional, e.g. \"all clear from EOC\")\n\n"
            "A new report about it reopens it.")
        if accepted:
            self.store.close_event(event_id, reason)
            self.event_states_changed()

    def reopen_event(self, event_id: int) -> None:
        self.store.reopen_event(event_id)
        self.event_states_changed()

    def event_states_changed(self) -> None:
        self.refresh_map_events()
        self.events_view.refresh()

    def quiet_hours_changed(self, hours: int) -> None:
        self.store.set_setting("events.quiet_hours", str(hours))
        set_quiet_hours(hours)
        self.event_states_changed()

    def exercise_in_progress(self) -> bool:
        return self.store.get_setting("exercise.in_progress", "0") == "1"

    def exercise_changed(self, on: bool) -> None:
        self.store.set_setting("exercise.in_progress", "1" if on else "0")
        self.update_exercise_marker()
        self.apply_news_rows_limit()
        self.refresh_map_events()
        self.events_view.refresh()
        self.review_data_changed()
        self.rescan_sources()      # exercise traffic joins (or leaves) the news lists and events

    def sender_grades(self) -> dict[str, str]:
        """Call sign -> the reliability grade its track record suggests (judged ones only)."""
        return {station: record.grade for station, record in self.store.sender_track_records().items()
                if record.grade != "F"}

    def show_sender_records(self) -> None:
        SendersDialog(self.store, self.format_display_time, self).exec()

    def event_report_ids(self, event_id: int) -> list[int]:
        return [report["report_id"] for report in self.store.event_reports(event_id)]

    def draft_followup_for_event(self, event_id: int) -> None:
        # The follow-up starts from the newest radio report (the network's own), else the newest.
        items = self.store.event_reports(event_id)
        radio = [report for report in items if report["source"] != "OSINT"]
        if items:
            self.draft_followup_for_report((radio or items)[-1]["report_id"])

    def show_event_id_on_map(self, event_id: int) -> None:
        event = self.map_events.event_by_id(event_id) or self.events_view.table.event_by_id(event_id)
        if event and event.points:
            self.show_event_on_map(event.points)

    def show_reports(self, report_ids) -> None:
        """Switch to the Reports list and select these reports."""
        self.set_news_mode("reports")
        self.tabs.setCurrentWidget(self.map_tab)
        self.analysis.clearSelection()
        wanted = set(report_ids)
        first = None
        for row in range(self.analysis.rowCount()):
            item = self.analysis.item(row, 0)
            if item is not None and item.data(self.REPORT_ROLE) in wanted:
                self.analysis.setRowHidden(row, False)
                self.analysis.selectionModel().select(
                    self.analysis.model().index(row, 0),
                    self.analysis.selectionModel().SelectionFlag.Select | self.analysis.selectionModel().SelectionFlag.Rows)
                first = first or item
        if first is not None:
            self.analysis.scrollToItem(first)

    def apply_news_rows_limit(self) -> None:
        visible_rows = self.news_rows.value()
        words = self.news_search.text().lower().split() if hasattr(self, "news_search") else []
        shown = 0
        for row in range(self.analysis.rowCount()):
            first = self.analysis.item(row, 0)
            message = first.data(Qt.ItemDataRole.UserRole + 1) if first is not None else None
            if isinstance(message, Message) and not world.message_covered(message, first.data(self.LOCATIONS_ROLE)):
                self.analysis.setRowHidden(row, True)       # outside the coverage
                continue
            if isinstance(message, Message) and not self.exercise_in_progress() \
                    and exercise_kind(message) == EXERCISE:
                self.analysis.setRowHidden(row, True)       # exercise traffic, outside an exercise
                continue
            if isinstance(message, Message) and message.source_application == "OSINT" \
                    and getattr(self, "news_radio_only", None) is not None and self.news_radio_only.isChecked():
                self.analysis.setRowHidden(row, True)       # Radio only
                continue
            if isinstance(message, Message) and self.map_filter_hides((message.source_application,),
                                                                      self.report_row_category(row)):
                self.analysis.setRowHidden(row, True)       # a source or category unticked under Map filters
                continue
            if words:   # searching: every match, however far down
                self.analysis.setRowHidden(row, not all(word in self.report_row_text(row) for word in words))
                continue
            status_item = self.analysis.item(row, self.STATUS_COLUMN)
            pinned = status_item is not None and status_item.data(self.STATUS_ROLE) in self.PINNED_STATUSES
            self.analysis.setRowHidden(row, shown >= visible_rows and not pinned)
            shown += 1

    def report_row_category(self, row: int) -> str:
        """A Reports-list row's map category: its category when newsworthy, else routine."""
        result = self.analysis.item(row, self.ANALYSIS_COLUMNS.index("Result"))
        category = self.analysis.item(row, self.ANALYSIS_COLUMNS.index("Category"))
        if result is None or result.text() != "NEWSWORTHY" or category is None:
            return "routine"
        return category.text()

    def report_row_text(self, row: int) -> str:
        """A Reports-list row's searchable text: its cells and the full message."""
        cells = [self.analysis.item(row, column).text() for column in range(self.analysis.columnCount())
                 if self.analysis.item(row, column) is not None]
        first = self.analysis.item(row, 0)
        message = first.data(Qt.ItemDataRole.UserRole + 1) if first is not None else None
        if isinstance(message, Message):
            cells += [message.raw_content, message.fields.get("sender", "")]
        return " ".join(cells).lower()

    def search_news(self, text: str) -> None:
        """Search the list under the map (events or reports, whichever is shown)."""
        found = self.map_events.set_search(text)
        self.apply_news_rows_limit()
        if not text.strip():
            self.news_found.setText("")
        elif self.news_mode == "events":
            self.news_found.setText(f"{found} found")
        else:
            shown = sum(not self.analysis.isRowHidden(row) for row in range(self.analysis.rowCount()))
            self.news_found.setText(f"{shown} found")

    def theme_changed(self) -> None:
        theme = str(self.theme.checkedAction().data())
        self.store.set_setting("ui.theme", theme)
        self.apply_theme(theme)

    def apply_theme(self, theme: str) -> None:
        app = QApplication.instance()
        if app is None:
            return
        palette = app.style().standardPalette()
        if theme == "dark":
            palette.setColor(QPalette.ColorRole.Window, QColor("#202124"))
            palette.setColor(QPalette.ColorRole.WindowText, QColor("#f1f3f4"))
            palette.setColor(QPalette.ColorRole.Base, QColor("#303134"))
            palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#3c4043"))
            palette.setColor(QPalette.ColorRole.Text, QColor("#f1f3f4"))
            palette.setColor(QPalette.ColorRole.Button, QColor("#303134"))
            palette.setColor(QPalette.ColorRole.ButtonText, QColor("#f1f3f4"))
            palette.setColor(QPalette.ColorRole.Highlight, QColor("#8ab4f8"))
            palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#202124"))
        app.setPalette(palette)

    def format_display_time(self, value: datetime | str) -> str:
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                return value
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        if self.time_zone.currentData() == "utc":
            value = value.astimezone(timezone.utc)
        else:
            value = value.astimezone()
        suffix = "Z" if self.time_zone.currentData() == "utc" else "L"
        return f"{value.strftime('%b-%d-%y %H:%M')}{suffix}"

    def refresh_display_times(self) -> None:
        for table in (self.messages, self.analysis):
            for row in range(table.rowCount()):
                item = table.item(row, 0)
                if item is not None:
                    timestamp = item.data(Qt.ItemDataRole.UserRole)
                    if timestamp:
                        item.setText(self.format_display_time(timestamp))
        self.search_history()
        # The events lists (Map and Events tabs), their panels, and Possible Misses show times too.
        if hasattr(self, "events_view"):      # (not yet built while the window starts)
            self.refresh_map_events()
            self.events_view.refresh()
            self.misses_view.refresh()

    def refresh_forms(self) -> None:
        install_default_forms(self.store)
        forms = self.store.list_watch_forms()
        self.clear_live_messages()
        self.watch_forms_page.set_forms(forms)
        self.rescan_sources()

    def rebuild_monitor(self) -> None:
        if self.adapter:
            adapters = [self.adapter]
            if self.magcommstat_adapter:
                adapters.append(self.magcommstat_adapter)
            if self.commstat_adapter:
                adapters.append(self.commstat_adapter)
            if self.flmsg_adapter:
                adapters.append(self.flmsg_adapter)
            if self.superspotter_adapter:
                adapters.append(self.superspotter_adapter)
            if getattr(self, "varac_adapter", None):
                adapters.append(self.varac_adapter)
            if self.osint_adapter:
                adapters.append(self.osint_adapter)
            if getattr(self, "analyst_adapter", None):
                adapters.append(self.analyst_adapter)
            if getattr(self, "aprs_adapter", None):
                adapters.append(self.aprs_adapter)
            self._monitor_forms = self.store.list_watch_forms()
            self._analyzer = self.create_analyzer()
            self.worker_config.emit(MonitorConfig(
                adapters, self._monitor_forms, self._analyzer, self.geocoding_enabled.isChecked(),
                preload_since=datetime.now(timezone.utc) - timedelta(hours=int(self.review_duration.currentData())),
                preload_limit=self.ANALYSIS_ROWS_LIMIT,
                exercise_in_progress=self.exercise_in_progress(),
            ))

    def operator_keywords(self) -> dict[str, list[str]]:
        """Keywords the operator added from Possible Misses, per category."""
        try:
            keywords = json.loads(self.store.get_setting("keywords", "{}") or "{}")
        except ValueError:
            return {}
        return {str(category): [str(word) for word in words] for category, words in keywords.items()}

    def excluded_keywords(self) -> dict[str, list[str]]:
        """Words the operator stopped using, per category (Reports → Keyword Noise)."""
        try:
            words = json.loads(self.store.get_setting("keywords.excluded", "{}") or "{}")
        except ValueError:
            return {}
        return {str(category): [str(word) for word in items] for category, items in words.items()}

    def set_keyword_excluded(self, category: str, keyword: str, excluded: bool) -> None:
        words = self.excluded_keywords()
        current = words.setdefault(category, [])
        if excluded and keyword not in current:
            current.append(keyword)
        elif not excluded and keyword in current:
            current.remove(keyword)
        self.store.set_setting("keywords.excluded", json.dumps({c: w for c, w in words.items() if w}, sort_keys=True))
        self.refresh_forms()        # a new analyzer, and the watch period checked again
        if self._noise_dialog is not None:
            self._noise_dialog.refresh(self.excluded_keywords())

    def add_analyst_entry(self) -> None:
        dialog = AnalystEntryDialog(LocationResolver(), self.store.get_setting("analyst.last_source", ""),
                                    self._entries_dialog or self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        entry = dialog.entry()
        self.store.set_setting("analyst.last_source", entry["source"])
        entry_id = self.store.add_analyst_entry(**entry)
        if dialog.location is not None:      # placed exactly where the operator said
            saved = next(e for e in self.store.analyst_entries(include_removed=True) if e["id"] == entry_id)
            self.store.save_place_correction(f"#msg:{message_hash(entry_message(saved))}", dialog.location)
        self.rescan_sources()                # read with the rest of the watch period
        if self._entries_dialog is not None:
            self._entries_dialog.refresh()

    def show_analyst_entries(self) -> None:
        self._entries_dialog = AnalystEntriesDialog(self.store, self.format_display_time, self)
        self._entries_dialog.add_requested.connect(self.add_analyst_entry)
        self._entries_dialog.remove_requested.connect(self.withdraw_analyst_entry)
        self._entries_dialog.exec()
        self._entries_dialog = None

    def withdraw_analyst_entry(self, entry_id: int) -> None:
        entry = next((e for e in self.store.analyst_entries() if e["id"] == entry_id), None)
        if entry is None:
            return
        self.store.remove_analyst_entry(entry_id, message_key(entry_message(entry)))
        self.rescan_sources()
        self.event_states_changed()
        if self._entries_dialog is not None:
            self._entries_dialog.refresh()

    def show_keyword_noise(self) -> None:
        self._noise_dialog = KeywordNoiseDialog(self.store, self.excluded_keywords(), self)
        self._noise_dialog.stop_requested.connect(lambda c, k: self.set_keyword_excluded(c, k, True))
        self._noise_dialog.resume_requested.connect(lambda c, k: self.set_keyword_excluded(c, k, False))
        self._noise_dialog.exec()
        self._noise_dialog = None

    def create_analyzer(self) -> NewsAnalyzer | None:
        mode = self.analysis_mode.checkedAction().data()
        rules = RuleBasedNewsAnalyzer.with_keywords(self.operator_keywords(), self.excluded_keywords())
        if mode == "rules":
            return rules
        # Rules first; the model reads only the messages the rules flag.
        model = OllamaNewsAnalyzer(
            model=self.ollama_model.text().strip() or "llama3.2",
            endpoint=self.ollama_endpoint.text().strip() or "http://127.0.0.1:11434",
        )
        model.examples = self.store.missed_decisions()
        return HybridNewsAnalyzer(model, rules)

    def update_model_examples(self) -> None:
        """The operator's latest Possible Misses decisions become the model's examples."""
        examples = self.store.missed_decisions()
        model = getattr(self._analyzer, "model", None)
        if isinstance(model, OllamaNewsAnalyzer):
            model.examples = examples
        if self.missed_scanner.analyzer is not None:
            self.missed_scanner.analyzer.examples = examples

    def add_operator_keyword(self, category: str, keyword: str) -> None:
        """Catch the next message like a confirmed miss: add the word to the category's watch
        form (so it is kept) and to the keyword rules (so it is flagged)."""
        keyword = keyword.strip().lower()
        if not keyword:
            return
        keywords = self.operator_keywords()
        if keyword not in keywords.setdefault(category, []):
            keywords[category].append(keyword)
            self.store.set_setting("keywords", json.dumps(keywords, sort_keys=True))
        term = r"\b" + re.escape(keyword)
        form = next((f for f in self.store.list_watch_forms() if f.application == ANY_APPLICATION and f.name == category), None)
        if form is None:
            form = WatchForm(ANY_APPLICATION, category, term, enabled=True, use_regex=True)
        elif term not in form.match_text:
            pattern = form.match_text if form.use_regex else re.escape(form.match_text)
            form = replace(form, match_text=f"(?:{pattern})|{term}" if pattern else term, use_regex=True, enabled=True)
        self.store.save_watch_form(form)
        self.refresh_forms()   # rebuilds the analyzer and re-checks the watch period

    def analysis_mode_changed(self) -> None:
        self.store.set_setting("analysis.mode", str(self.analysis_mode.checkedAction().data()))
        self.configure_missed_check()
        # Re-check the whole watch period with the new analyzer, not only new traffic;
        # results it already made are reused, so this costs little after the first time.
        self.rescan_sources()

    def analysis_settings_changed(self) -> None:
        model, endpoint = self.ollama_model.text().strip(), self.ollama_endpoint.text().strip()
        if (model, endpoint) == (self.store.get_setting("ollama.model", "llama3.2"),
                                 self.store.get_setting("ollama.endpoint", "http://127.0.0.1:11434")):
            return   # editing finished without a change
        self.store.set_setting("ollama.model", model)
        self.store.set_setting("ollama.endpoint", endpoint)
        self.configure_missed_check()
        if self.analysis_mode.checkedAction().data() == "ollama":
            self.rescan_sources()   # a different model re-checks the watch period

    def add_form(self) -> None:
        dialog = WatchFormDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        form = dialog.watch_form()
        try:
            self.store.save_watch_form(form)
        except sqlite3.Error as error:
            QMessageBox.critical(self, "Unable to save watch form", str(error))
            return
        self.refresh_forms()

    def edit_form(self, current: WatchForm | None = None) -> None:
        current = current or self.watch_forms_page.selected_form()
        if current is None:
            return
        dialog = WatchFormDialog(self, current)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        updated = dialog.watch_form()
        try:
            if updated.name != current.name:
                self.store.delete_watch_form(current.application, current.name)
            self.store.save_watch_form(updated)
        except sqlite3.Error as error:
            QMessageBox.critical(self, "Unable to save watch form", str(error))
            return
        self.refresh_forms()

    def form_toggled(self, form: WatchForm, enabled: bool) -> None:
        self.store.save_watch_form(replace(form, enabled=enabled))
        self.watch_forms_page.set_forms(self.store.list_watch_forms())
        self.rescan_sources()
        self.poll()

    def remove_form(self, form: WatchForm | None = None) -> None:
        form = form or self.watch_forms_page.selected_form()
        if form is None:
            return
        answer = QMessageBox.question(
            self.watch_forms_dialog, "Remove watch form",
            f"Remove the watch form “{form.name}” ({form.application})?\n\n"
            "To pause it instead, uncheck it. Reports it already found are kept.")
        if answer == QMessageBox.StandardButton.Yes:
            self.store.delete_watch_form(form.application, form.name)
            self.refresh_forms()

    def import_forms(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import watch forms", "", "JSON files (*.json);;All files (*)"
        )
        if not path:
            return
        try:
            forms = forms_from_json(Path(path).read_text(encoding="utf-8"))
            for form in forms:
                self.store.save_watch_form(form)
        except (OSError, ValueError, sqlite3.Error) as error:
            QMessageBox.critical(self, "Unable to import watch forms", str(error))
            return
        self.refresh_forms()
        QMessageBox.information(self, "Watch forms imported", f"Imported {len(forms)} watch form(s).")

    def export_forms(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export watch forms", "s2-watch-forms.json", "JSON files (*.json);;All files (*)"
        )
        if not path:
            return
        try:
            Path(path).write_text(
                forms_to_json(self.store.list_watch_forms()), encoding="utf-8"
            )
        except OSError as error:
            QMessageBox.critical(self, "Unable to export watch forms", str(error))
            return
        QMessageBox.information(self, "Watch forms exported", f"Exported watch forms to:\n{path}")

    def poll(self) -> None:
        self.update_application_status()
        if self.watch_forms_dialog.isVisible():
            self.update_osint_status()
        monitored = self.monitored_applications()
        statuses = []
        for application, adapter in (
            ("JS8Call", self.adapter),
            ("MagCommstat", self.magcommstat_adapter),
            ("Commstat", self.commstat_adapter),
            ("FLMSG", self.flmsg_adapter),
            ("JS8SuperSpotter", self.superspotter_adapter),
            ("VarAC", getattr(self, "varac_adapter", None)),
            ("APRS", getattr(self, "aprs_adapter", None)),
            ("OSINT", self.osint_adapter),
        ):
            if adapter:
                status = self.application_status(application, adapter, monitored)
                statuses.append(f"{application}: {'not monitored' if status == self.NOT_MONITORED else status}")
        if statuses:
            text = " | ".join(statuses)
            if not monitored:
                text = "No watch forms enabled — Configuration → Watch Forms… | " + text
            self.status.setText(text)
        analyzer = self._analyzer
        if getattr(analyzer, "last_error", None):
            self.status.setText(f"{self.status.text()}; Ollama unavailable, using rules: {analyzer.last_error}")

    def update_application_status(self) -> None:
        adapters = {
            "JS8Call": self.adapter,
            "MagCommstat": self.magcommstat_adapter,
            "Commstat": self.commstat_adapter,
            "FLMSG": self.flmsg_adapter,
            "JS8SuperSpotter": self.superspotter_adapter,
            "VarAC": getattr(self, "varac_adapter", None),
            "APRS": getattr(self, "aprs_adapter", None),
            "OSINT": self.osint_adapter,
        }
        monitored = self.monitored_applications()
        for application, adapter in adapters.items():
            status = self.application_status(application, adapter, monitored)
            connected = status.startswith("Connected")
            if application not in monitored or status.startswith(("Off", "Needs")):
                color = "#757575"
            else:
                color = "#2e7d32" if connected else "#c62828"
            self.application_status_lights[application].setText(f"● {application}: {status}")
            self.application_status_lights[application].setStyleSheet(f"color: {color};")

    NOT_MONITORED = "Not monitored — no watch form enabled"

    def monitored_applications(self) -> set[str]:
        applications = {form.application for form in self._monitor_forms if form.enabled}
        if ANY_APPLICATION in applications:
            return set(self.application_status_lights)
        return applications

    def application_status(self, application: str, adapter, monitored: set[str]) -> str:
        # Adapters for applications without an enabled watch form are never polled, so
        # their own status would read "Disconnected" even when the application is running.
        if application not in monitored:
            return self.NOT_MONITORED
        if adapter is None and application == "APRS":
            return "Off (turn on in Configuration → Sources)"
        return getattr(adapter, "status", "Disconnected") if adapter else "Disconnected"

    def handle_batch(self, batch: list[ProcessedMessage]) -> None:
        # Insert the whole batch with sorting off, then sort and trim once: re-sorting
        # after every row made large backlogs freeze the window.
        alerts: list[tuple[AnalysisResult, int | None]] = []   # with each one's report
        live_sorting = self.messages.isSortingEnabled()
        analysis_sorting = self.analysis.isSortingEnabled()
        self.messages.setSortingEnabled(False)
        self.analysis.setSortingEnabled(False)
        for processed in batch:
            if not processed.preloaded:   # Live Monitor shows traffic as it is read
                self.insert_live_row(processed.message)
            report = processed.report
            if (not processed.preloaded and report is not None and report.new_report     # once, not on a re-read
                    and exercise_kind(processed.message) == EXERCISE):
                self.exercise_received(processed, report)
            shown = self.shown_report_item(report.report_id) if report else None
            if shown is not None:
                # Another copy of a report already on screen: count it, don't repeat it.
                self.analysis.item(shown.row(), self.SEEN_COLUMN).setText(self.seen_text(report))
                if processed.result and not processed.preloaded:
                    # A fresh analysis (e.g. by Ollama after switching modes) replaces the shown one.
                    self.update_analysis_row(shown.row(), processed.result)
                continue
            self.map_view.add_message(processed.message, processed.locations,
                                      dimmed=bool(report and report.status == "ignored"))
            if report is not None:
                self.remember_marker_report(processed.message, report.report_id)
            if processed.result:
                item = self.insert_analysis_row(processed.message, processed.result, report, processed.locations)
                if report:
                    self._report_items[report.report_id] = item
                # Alert once per report, and not again for reports re-read by a re-scan.
                ignored = report is not None and report.status == "ignored"
                # Outside the focus regions only high-urgency reports alert.
                secondary = not self.in_focus(report.region if report else None, processed.locations)
                if secondary and processed.result.urgency != "high":
                    ignored = True
                if (report is None or report.new_report) and not ignored and self.should_alert(processed.result):
                    alerts.append((processed.result, report.report_id if report else None))
        self.trim_oldest_rows(self.messages, self.LIVE_ROWS_LIMIT)
        if self.trim_oldest_rows(self.analysis, self.ANALYSIS_ROWS_LIMIT):
            self._report_items = {
                int(item.data(self.REPORT_ROLE)): item
                for row in range(self.analysis.rowCount())
                if (item := self.analysis.item(row, 0)) is not None and item.data(self.REPORT_ROLE) is not None
            }
        self.messages.setSortingEnabled(live_sorting)
        self.analysis.setSortingEnabled(analysis_sorting)
        if any(processed.result for processed in batch):
            self.analysis.sortItems(0, Qt.SortOrder.DescendingOrder)
            self.apply_news_rows_limit()
        self.show_alerts(alerts)
        if any(processed.report for processed in batch):
            self.metrics_view.data_changed()
            self.events_data_changed()
        if any(processed.message.source_application != "OSINT" and not processed.preloaded for processed in batch):
            self.radio_view.data_changed()

    def shown_report_item(self, report_id: int) -> QTableWidgetItem | None:
        item = self._report_items.get(report_id)
        if item is not None and item.tableWidget() is self.analysis:
            return item
        self._report_items.pop(report_id, None)
        return None

    @staticmethod
    def seen_text(report) -> str:
        if report is None or report.copies <= 1:
            return "1×"
        return f"{report.copies}× · {', '.join(report.sources)}"

    @staticmethod
    def trim_oldest_rows(table: QTableWidget, limit: int) -> bool:
        """Keep at most ``limit`` rows from each source application (column 1), dropping the
        oldest: a busy source (OSINT) can't push a quiet radio source's rows out."""
        by_application: dict[str, list[int]] = {}
        for row in range(table.rowCount()):
            item = table.item(row, 1)
            by_application.setdefault(item.text() if item is not None else "", []).append(row)
        if all(len(rows) <= limit for rows in by_application.values()):
            return False
        def age_key(row):
            item = table.item(row, 0)
            if item is None:
                return ""
            # Newsworthiness drops rest-of-U.S. reports before focus-region ones.
            priority = item.data(PriorityItem.SORT_ROLE)
            return str(priority if priority is not None else item.data(Qt.ItemDataRole.UserRole))
        doomed = []
        for rows in by_application.values():
            if len(rows) > limit:
                doomed += sorted(rows, key=age_key)[:len(rows) - limit]
        for row in sorted(doomed, reverse=True):
            table.removeRow(row)
        return True

    def show_match(self, message: Message, locations=None) -> None:
        sorting_enabled = self.messages.isSortingEnabled()
        self.messages.setSortingEnabled(False)
        self.insert_live_row(message)
        self.trim_oldest_rows(self.messages, self.LIVE_ROWS_LIMIT)
        self.messages.setSortingEnabled(sorting_enabled)
        self.map_view.add_message(message, locations)

    def insert_live_row(self, message: Message) -> None:
        row = self.messages.rowCount()
        self.messages.insertRow(row)
        values = (
            self.format_display_time(message.received_at),
            message.source_application,
            sender_of(enrich(message)),
            recipient_of(enrich(message)),
            message.form_name or "",
            self.message_text(message),
        )
        for column, value in enumerate(values):
            item = SortableTableItem(value) if column == 0 else QTableWidgetItem(value)
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, message.received_at.isoformat())
                item.setData(Qt.ItemDataRole.UserRole + 1, message)
            self.messages.setItem(row, column, item)
        if exercise_kind(message) == EXERCISE:
            tint_row(self.messages, row)

    def clear_live_messages(self) -> None:
        self.messages.setRowCount(0)

    def show_message_details(self, row: int, _column: int) -> None:
        """A Live Monitor row: the message window (its form, copies and source)."""
        first = self.messages.item(row, 0)
        message = first.data(Qt.ItemDataRole.UserRole + 1) if first is not None else None
        if isinstance(message, Message):
            self.open_message_window(message=message)

    def show_analysis_details(self, row: int, _column: int) -> None:
        """A Reports-list row: the message window, with S2 Watch's judgement of it."""
        first = self.analysis.item(row, 0)
        message = first.data(Qt.ItemDataRole.UserRole + 1) if first is not None else None
        report_id = first.data(self.REPORT_ROLE) if first is not None else None
        judgement = [(header, item.text()) for column, header in enumerate(self.ANALYSIS_COLUMNS)
                     if header in ("Result", "Status", "Official", "Region", "Category", "Urgency", "Confidence",
                                   "Seen", "Summary")
                     and (item := self.analysis.item(row, column)) is not None]
        self.open_message_window(report_id=int(report_id) if report_id is not None else None,
                                 message=message if isinstance(message, Message) else None, judgement=judgement)

    def open_message_window(self, *, report_id: int | None = None, message: Message | None = None,
                            message_id: int | None = None, judgement=None) -> None:
        """Any message, from any tab: its form as a card, every copy, its source, its station."""
        event_id = self.store.report_event_id(report_id) if report_id is not None else None
        window = MessageWindow(self.store, self.format_display_time, self, report_id=report_id, message=message,
                               message_id=message_id, event_id=event_id, flmsg_folder=flmsg_folder(self.store),
                               my_call=self.store.get_setting("operator.callsign", ""), judgement=judgement)
        window.open_event.connect(self.open_event)
        window.exec()

    def open_radio_item(self, item) -> None:
        if isinstance(item, tuple) and item[0] == "station":
            window = MessageWindow(self.store, self.format_display_time, self, message=Message("", ""),
                                   my_call=self.store.get_setting("operator.callsign", ""))
            window.setWindowTitle(f"Station {item[1]}")
            window.browser.setHtml(window.station_html(item[1]))
            window.exec()
            return
        copy = item.copies[0] if item.copies else None
        self.open_message_window(report_id=item.report_id, message=item.message,
                                 message_id=copy.message_id if copy else None)

    def configure_geocoder(self) -> None:
        # Geocoding runs on the polling thread, which gets the setting with its configuration.
        self.rebuild_monitor()

    def geocoding_setting_changed(self) -> None:
        self.store.set_setting("geocoding.enabled", "1" if self.geocoding_enabled.isChecked() else "0")
        self.configure_geocoder()

    def map_filters_changed(self) -> None:
        for kind, checkbox in self.map_kind_filters.items():
            self.store.set_setting(f"map.filter.kind.{kind}", "1" if checkbox.isChecked() else "0")
        applications = {
            application for application, checkbox in self.map_application_filters.items()
            if checkbox.isChecked()
        }
        kinds = set()
        if self.map_station_filter.isChecked():
            kinds.add("station")
        if self.map_news_filter.isChecked():
            kinds.add("news")
        if self.map_region_location_filter.isChecked():
            kinds.add("region")
        categories = {
            category for category, checkbox in self.map_category_filters.items()
            if checkbox.isChecked()
        }
        for application, checkbox in self.map_application_filters.items():
            self.store.set_setting(
                f"map.filter.application.{application}",
                "1" if checkbox.isChecked() else "0",
            )
        for category, checkbox in self.map_category_filters.items():
            self.store.set_setting(
                f"map.filter.category.{category}",
                "1" if checkbox.isChecked() else "0",
            )
        self.store.set_setting("map.filter.outages_only", "1" if self.map_outages_only.isChecked() else "0")
        self.map_view.set_outages_only(self.map_outages_only.isChecked())
        self.map_view.set_filters(applications, kinds, categories)
        # The lists under the map follow the same source and category ticks as the markers.
        self.refresh_map_events()
        self.apply_news_rows_limit()

    def map_filter_hides(self, applications, category: str) -> bool:
        """True when the map's ticks hide every one of these source applications, or the category."""
        shown = {application for application, box in self.map_application_filters.items() if box.isChecked()}
        hidden_category = category in self.map_category_filters and not self.map_category_filters[category].isChecked()
        return hidden_category or not any(application in shown for application in applications)

    def map_legend_changed(self) -> None:
        visible = self.map_legend_filter.isChecked()
        self.store.set_setting("map.legend.visible", "1" if visible else "0")
        self.map_view.set_legend_visible(visible)

    def map_online_tiles_changed(self) -> None:
        enabled = self.map_online_tiles.isChecked()
        self.store.set_setting("map.tiles.online", "1" if enabled else "0")
        self.map_view.set_online_tiles(enabled)

    def map_regions_changed(self) -> None:
        visible = self.map_regions_filter.isChecked()
        self.store.set_setting("map.regions.visible", "1" if visible else "0")
        self.map_view.set_regions_visible(visible)

    def aircraft_kinds_changed(self) -> None:
        kinds = {kind: checkbox.isChecked() for kind, checkbox in self.aircraft_kind_filters.items()}
        for kind, shown in kinds.items():
            self.store.set_setting(f"map.aircraft.kind.{kind}", "1" if shown else "0")
        aircraft_on = self.map_overlay_filters["aircraft"].isChecked()
        for checkbox in self.aircraft_kind_filters.values():
            checkbox.setEnabled(aircraft_on)
        for kind, only in self.aircraft_kind_lists.items():
            only.setEnabled(aircraft_on and kinds[kind])
        self.map_view.set_aircraft_kinds(kinds)
        # Civilian and medevac aircraft come only from the general-traffic sweeps; with
        # both hidden, fetch just military and emergencies (saves most of the data).
        self.aircraft_poller.set_general_traffic(kinds["civil"] or kinds["medical"])

    def aircraft_lists_changed(self) -> None:
        lists = {}
        for kind, only in self.aircraft_kind_lists.items():
            self.store.set_setting(f"map.aircraft.only.{kind}", only.text().strip())
            lists[kind] = parse_aircraft_list(only.text())
        self.map_view.set_aircraft_lists(lists)

    def map_overlay_changed(self, overlay: str) -> None:
        visible = self.map_overlay_filters[overlay].isChecked()
        self.store.set_setting(f"map.{overlay}.visible", "1" if visible else "0")
        self.map_view.set_overlay_visible(overlay, visible)
        if overlay == "aircraft":
            self.aircraft_poller.set_enabled(visible)
            self.aircraft_kinds_changed()

    def update_news_label(self) -> None:
        # The table holds reports from the review window read at startup plus new traffic.
        chosen = self.focus_label()
        kind = "Events" if getattr(self, "news_mode", "events") == "events" else "Reports"
        self.news_label.setText(
            f"<b>Newsworthiness: {kind}</b> — from the last {self.review_duration.currentText()}"
            + (f", <b>focus {chosen} first</b>, then the rest" if chosen else "")
            + (f" · coverage: {world.describe()}" if world.COVERAGE != {"us"} else "")
            + " <span style='color:gray'>(focus: Configuration → Focus Regions)</span>"
        )

    def map_radar_changed(self) -> None:
        visible = self.map_radar_filter.isChecked()
        self.store.set_setting("map.radar.visible", "1" if visible else "0")
        self.map_view.set_radar_visible(visible)

    def show_analysis(self, message: Message, result: AnalysisResult) -> None:
        sorting_enabled = self.analysis.isSortingEnabled()
        self.analysis.setSortingEnabled(False)
        self.insert_analysis_row(message, result)
        self.trim_oldest_rows(self.analysis, self.ANALYSIS_ROWS_LIMIT)
        self.analysis.setSortingEnabled(sorting_enabled)
        self.analysis.sortItems(0, Qt.SortOrder.DescendingOrder)
        self.apply_news_rows_limit()
        self.show_alerts([(result, None)] if self.should_alert(result) else [])

    def update_analysis_row(self, row: int, result: AnalysisResult) -> None:
        values = {"Result": "NEWSWORTHY" if result.newsworthy else "routine", "Category": result.category,
                  "Urgency": result.urgency, "Confidence": f"{result.confidence:.0%}", "Summary": result.summary}
        for column, value in values.items():
            item = self.analysis.item(row, self.ANALYSIS_COLUMNS.index(column))
            if item is not None and item.text() != value:
                item.setText(value)
        first = self.analysis.item(row, 0)
        message = first.data(Qt.ItemDataRole.UserRole + 1) if first else None
        if isinstance(message, Message):
            self.map_view.set_message_category(message, result.category if result.newsworthy else "routine")

    def insert_analysis_row(self, message: Message, result: AnalysisResult, report=None,
                            locations=None) -> QTableWidgetItem:
        label = "NEWSWORTHY" if result.newsworthy else "routine"
        row = self.analysis.rowCount()
        self.analysis.insertRow(row)
        values = (
            self.format_display_time(message.received_at),
            message.source_application,
            message.form_name or "",
            label,
            self.status_text(report.status, report.note) if report else "",
            "",
            self.region_text(report),
            result.category,
            result.urgency,
            f"{result.confidence:.0%}",
            self.seen_text(report),
            result.summary,
            self.message_text(message),
            message.fields.get("filename", ""),      # the FLMSG file it came in
        )
        first = None
        for column, value in enumerate(values):
            item = PriorityItem(value) if column == 0 else QTableWidgetItem(value)
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, message.received_at.isoformat())
                item.setData(Qt.ItemDataRole.UserRole + 1, message)
                if report is not None:
                    item.setData(self.REPORT_ROLE, report.report_id)
                item.setData(self.REGION_ROLE, report.region if report else None)
                item.setData(self.LOCATIONS_ROLE, list(locations or []))
                self.set_priority_key(item)
                first = item
            self.analysis.setItem(row, column, item)
        self.style_report_row(row, report.status if report else "")
        if exercise_kind(message) == EXERCISE:
            tint_row(self.analysis, row)
        self.update_corroboration(row)
        self.map_view.set_message_category(message, result.category if result.newsworthy else "routine")
        return first

    # -- report labels (triage) -------------------------------------------------------

    # -- official corroboration ---------------------------------------------------------

    def nws_alerts_updated(self, alerts: list[dict]) -> None:
        self.nws_alerts = alerts
        self.refresh_official()

    def refresh_official(self) -> None:
        self.official = official_items(
            osint_sources.cached_messages({"EARTHQUAKE", "SPC STORM REPORT", "WILDFIRE", "FEMA DECLARATION", "FAA TFR",
                                           "STORM REPORT", "RIVER FLOOD", "TROPICAL CYCLONE", "FIRE DETECTION",
                                           "IPAWS ALERT"}),
            self._official_resolver,
        )
        for row in range(self.analysis.rowCount()):
            self.update_corroboration(row)
        self.analysis.resizeColumnToContents(self.OFFICIAL_COLUMN)

    def update_corroboration(self, row: int) -> None:
        """Mark a report that an active NWS alert at the same place confirms."""
        item = self.analysis.item(row, 0)
        official = self.analysis.item(row, self.OFFICIAL_COLUMN)
        message = item.data(Qt.ItemDataRole.UserRole + 1) if item else None
        if not isinstance(message, Message) or official is None or message.source_application == "OSINT":
            return  # OSINT items are official sources themselves
        summary = self.analysis.item(row, self.ANALYSIS_COLUMNS.index("Summary"))
        found = corroborate(f"{message.raw_content} {summary.text() if summary else ''}",
                            item.data(self.LOCATIONS_ROLE) or [], message.received_at, self.nws_alerts, self.official)
        text = found.text() if found else ""
        if official.text() != text:
            official.setText(text)
            official.setToolTip(
                (f"{found.source} {found.event} matches this report's hazard and location"
                 + (f" (issued {found.sent})" if found.sent else "")
                 + (f"; {found.others} more official source(s) also match" if found.others else "") + ".") if found else "")
            report_id = item.data(self.REPORT_ROLE)
            if report_id is not None:
                self.store.set_corroboration(int(report_id), text)

    # -- focus regions ------------------------------------------------------------------

    def in_focus(self, region: int | None, locations=None) -> bool:
        """In a focus region or the area of responsibility; with neither chosen, every report
        is primary."""
        points = [(location.lat, location.lon) for location in locations or ()
                  if location.level not in ("state", "region")]
        return not focus.has_focus(self.focus_regions) or focus.point_in_focus(region, points, self.focus_regions)

    def set_priority_key(self, item: QTableWidgetItem) -> None:
        region = item.data(self.REGION_ROLE)
        received = datetime.fromisoformat(str(item.data(Qt.ItemDataRole.UserRole)))
        if received.tzinfo is None:
            received = received.replace(tzinfo=timezone.utc)
        primary = self.in_focus(region if region is None else int(region), item.data(self.LOCATIONS_ROLE))
        item.setData(PriorityItem.SORT_ROLE, f"{'1' if primary else '0'}|{received.astimezone(timezone.utc).isoformat()}")

    @staticmethod
    def region_text(report) -> str:
        if report is None or (report.region is None and not report.state):
            return "—"
        parts = [f"R{report.region}"] if report.region is not None else []
        if report.state:
            parts.append(report.state)
        return " · ".join(parts)

    def focus_regions_changed(self) -> None:
        self.focus_regions = {int(action.data()) for action in self.focus_actions if action.isChecked()}
        self.no_focus_action.setChecked(not focus.has_focus(self.focus_regions))
        self.store.set_setting("focus.regions", ",".join(str(region) for region in sorted(self.focus_regions)))
        self.apply_focus(fit_map=True)

    def clear_focus_regions(self) -> None:
        for action in self.focus_actions:
            action.setChecked(False)
        if focus.AREA is not None:
            self.set_focus_area(None)
        self.focus_regions_changed()

    def choose_coverage(self) -> None:
        """Configuration → Coverage…: a dialog that stays open while areas are ticked; OK applies them."""
        from s2_watch.ui.coverage_dialog import CoverageDialog

        dialog = CoverageDialog(self, world.COVERAGE)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.chosen() != world.COVERAGE:
            self.set_coverage_areas(dialog.chosen())

    def set_coverage_areas(self, chosen: set[str]) -> None:
        chosen = {key for key in chosen if key in world.AREA_NAMES} or {"us"}   # something must be covered
        before = set(world.COVERAGE)
        world.set_coverage(chosen)
        self.store.set_setting("coverage.areas", ",".join(key for key, _label in world.AREAS if key in chosen))
        # Worldwide disasters (GDACS) matter once the coverage reaches beyond the U.S.
        if (chosen - {"us"}) and not (before - {"us"}) and "gdacs" not in self.enabled_osint_sources():
            self.watch_forms_page.osint_boxes["gdacs"].setChecked(True)
        for name in osint_sources.COVERAGE_DEPENDENT | (osint_sources.US_ONLY if "us" not in chosen else set()):
            osint_sources.forget(name)
        # What is already on screen follows the coverage too: markers, reports and events outside it hide.
        self.map_view.coverage_changed()
        self.apply_news_rows_limit()
        self.refresh_map_events()
        self.events_view.refresh()
        self.radio_view.refresh()
        self.misses_view.refresh()
        self.refresh_official()
        self.rescan_sources()
        self.update_news_label()
        self.notify(f"Coverage: {world.describe()}", 10_000)

    def choose_focus_area(self) -> None:
        dialog = FocusAreaDialog(focus.AREA, LocationResolver(), self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.area() is not None:
            self.set_focus_area(dialog.area())
        else:
            self.focus_area_action.setChecked(focus.AREA is not None)

    def set_focus_area(self, area) -> None:
        focus.set_area(area)
        self.store.set_setting("focus.area", area.to_json() if area else "")
        self.focus_area_action.setChecked(area is not None)
        self.clear_area_action.setEnabled(area is not None)
        self.no_focus_action.setChecked(not focus.has_focus(self.focus_regions))
        self.apply_focus(fit_map=False)

    def apply_focus(self, fit_map: bool = False) -> None:
        """Re-rank Newsworthiness and update the map and Metrics for the focus regions."""
        for row in range(self.analysis.rowCount()):
            item = self.analysis.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole):
                self.set_priority_key(item)
        self.analysis.sortItems(0, Qt.SortOrder.DescendingOrder)
        self.apply_news_rows_limit()
        self.map_view.set_focus_regions(sorted(self.focus_regions), fit_map)
        self.map_view.set_focus_area(focus.AREA)
        self.aircraft_poller.set_focus(self.focus_regions)
        self.metrics_view.set_focus_regions(self.focus_regions)
        self.events_view.set_focus_regions(self.focus_regions)
        self.refresh_map_events()
        self.update_news_label()
        chosen = self.focus_label()
        self.setWindowTitle(f"S2 Watch {APP_VERSION}" + (f" — focus {chosen}" if chosen else ""))

    def focus_label(self) -> str:
        parts = [", ".join(f"R{region}" for region in sorted(self.focus_regions))] if self.focus_regions else []
        if focus.AREA is not None:
            parts.append(focus.AREA.describe())
        return " + ".join(parts)

    def status_text(self, status: str, note: str = "") -> str:
        label = self.STATUS_LABELS.get(status, "")
        return f"{label} · {note}" if label and note else label

    def style_report_row(self, row: int, status: str) -> None:
        """Ignored reports stay visible but greyed out; labelled ones show their status in bold."""
        muted = self.analysis.palette().color(QPalette.ColorRole.PlaceholderText)
        status_item = self.analysis.item(row, self.STATUS_COLUMN)
        if status_item is not None:
            status_item.setData(self.STATUS_ROLE, status)
        for column in range(self.analysis.columnCount()):
            item = self.analysis.item(row, column)
            if item is None:
                continue
            item.setForeground(QBrush(muted) if status == "ignored" else QBrush())
            font = QFont(item.font())
            font.setItalic(status == "ignored")
            font.setBold(column == self.STATUS_COLUMN and status in ("interest", "followup"))
            item.setFont(font)

    def selected_report_rows(self) -> list[tuple[int, int]]:
        """(row, report id) for each selected Newsworthiness row that belongs to a report."""
        rows = []
        for index in self.analysis.selectionModel().selectedRows():
            item = self.analysis.item(index.row(), 0)
            report_id = item.data(self.REPORT_ROLE) if item else None
            if report_id is not None:
                rows.append((index.row(), int(report_id)))
        return rows

    def show_report_menu(self, position) -> None:
        rows = self.selected_report_rows()
        if not rows:
            return
        menu = QMenu(self)
        heading = menu.addAction(f"{len(rows)} report{'s' if len(rows) != 1 else ''} selected")
        heading.setEnabled(False)
        mark = menu.addMenu("Mark as")
        for action in self.report_actions:
            mark.addAction(action)
        menu.addAction(self.edit_note_action)
        draft = menu.addAction("Draft follow-up report…")
        draft.setEnabled(len(rows) == 1)
        draft.triggered.connect(lambda: self.draft_followup(rows[0][0], rows[0][1]))
        menu.exec(self.analysis.viewport().mapToGlobal(position))

    def configure_missed_check(self) -> None:
        ollama = self.analysis_mode.checkedAction().data() == "ollama"
        self.missed_check_action.setEnabled(ollama)
        self.missed_scanner.configure(ollama and self.missed_check_action.isChecked(),
                                      self.ollama_model.text().strip() or "llama3.2",
                                      self.ollama_endpoint.text().strip() or "http://127.0.0.1:11434",
                                      examples=self.store.missed_decisions())

    def missed_check_changed(self, enabled: bool) -> None:
        self.store.set_setting("missed.enabled", "1" if enabled else "0")
        self.configure_missed_check()

    def missed_progress(self, checked: int, waiting: int) -> None:
        self.misses_view.show_progress(checked, waiting, self.missed_scanner.last_error)

    def add_missed_report(self, key: str, message: Message, result: AnalysisResult, place: str = "",
                          keyword: str = "") -> None:
        """Save a possible miss the operator confirmed (and corrected) as a report, and show it."""
        matched = replace(message, form_name="Ollama find")
        message_id = self.store.save_message(matched, message_key(message), legacy_message_key(message))
        self.store.save_analysis(message_id, result, "operator")   # the operator's decision: kept for good
        # A place the operator typed wins over what the message's own words give.
        locations = (self._official_resolver.resolve(Message(message.source_application, place)) if place else []) \
            or self._official_resolver.resolve(matched)
        area = next((location for location in locations if location.state or location.region), None)
        report = self.store.assign_report(message_id, matched, result, state=(area.state or "") if area else "",
                                          region=area.region if area else None)
        text = f"{readable_text(message)} {result.summary}"
        self.store.assign_event(report.report_id, result.category, report_hazards(text),
                                place_from_locations(locations), place_title(result.summary, locations), incident_key(message),
                                key_terms(text), marks=incident_marks(text))
        self.store.set_missed_status(key, "added", corrected=result)
        self.handle_batch([ProcessedMessage(matched, result, locations, report)])
        self.update_model_examples()
        if keyword:
            self.add_operator_keyword(result.category, keyword)

    def fetch_missed_news(self) -> None:
        """Tools → Fetch Missed News: GDELT's news for a stretch S2 Watch didn't save."""
        from s2_watch.ui.backfill_dialog import BackfillDialog

        if self.osint_adapter is None or not self.osint_adapter.fetchers:
            QMessageBox.information(self, "Fetch missed news", "The official and news feeds (OSINT) are off: turn them "
                                    "on under Configuration → Watch Forms, then fetch the missed news.")
            return

        def deliver(messages) -> int:
            added = self.osint_adapter.inject(messages)
            if added:
                self.notify(f"Fetched {added} missed news stories from GDELT; analysing and grouping them")
            return added

        self._backfill_dialog = BackfillDialog(self.store.news_gap(), deliver, self)
        self._backfill_dialog.show()

    def show_event_on_map(self, points) -> None:
        self.tabs.setCurrentWidget(self.map_tab)
        self.map_view.show_area(points)

    def _s2_js8(self, text: str) -> str:
        return js8_report(text, self.store.get_setting("operator.callsign", ""))

    def briefing_events(self, key: str, start: datetime | None) -> list:
        """The events a briefing period covers: since ``start``, or the Events tab's (start None)."""
        if start is None:
            return self.events_view.visible_events()
        return [event for event in self.store.events_since(start) if world.event_covered(event)]

    def briefing_text(self, events, start: datetime, now: datetime) -> str:
        hours = hours_between(start, now)
        magcon = self.store.get_setting("magcon.status", DEFAULT_MAGCON)
        background = period_background(events, self.nws_alerts, osint_sources.cached_messages(BACKGROUND_KINDS), now,
                                       start, magcon, world.describe() if world.COVERAGE != {"us"} else "")
        return s2_briefing_report(events, now, hours, self.focus_regions, last_briefing(self.store), magcon=magcon,
                                  reports_of=self.store.event_reports, grades=self.sender_grades(),
                                  quiet_for=self.quiet_near_event, background=background,
                                  assessments={event.event_id: accepted for event in events
                                               if (accepted := self.store.accepted_assessment(event.event_id))})

    def draft_briefing(self, *_args) -> None:
        """Draft briefing (the Reports menu, the Map and Events tabs, Needs Review, Reports): one
        way everywhere. It asks the period (since the last briefing by default) and which events."""
        now = datetime.now(timezone.utc)
        chooser = BriefingPeriodDialog(self.store, self.briefing_events, self.format_display_time, self, now,
                                       concern_of=self.event_concern)
        if chooser.exec() != QDialog.DialogCode.Accepted:
            return
        start = chooser.start
        if start is None:     # the Events tab's period
            start = now - timedelta(hours=self.events_view.period_hours())
        self.open_briefing(self.briefing_text(chooser.events, start, now))

    def open_briefing(self, text: str, draft_id: int | None = None, subject: str = "") -> None:
        ollama = None
        if self.analysis_mode.checkedAction().data() == "ollama":
            ollama = (self.ollama_endpoint.text().strip() or "http://127.0.0.1:11434",
                      self.ollama_model.text().strip() or "llama3.2")
        dialog = FollowUpDialog(
            None, self.store, self, ollama=ollama, text=text, js8=self._s2_js8,
            title=f"Saved MAGNET S2 briefing — {subject}" if subject else "Draft MAGNET S2 briefing",
            file_prefix="MAGNET_S2", suggest_fn=draft_s2_assessment,
            suggest_label="Suggest assessment && gaps (Ollama)", mark_label="Mark briefing sent",
            marked_label="Briefing marked sent", callsign=self.store.get_setting("operator.callsign", ""),
            export=True, draft_kind="briefing", draft_id=draft_id,
        )
        dialog.exec()
        if dialog.marked:   # the next briefing flags what is new since this one
            self.store.set_setting(LAST_BRIEFING_SETTING, datetime.now(timezone.utc).isoformat())
        self.drafts_changed()

    def check_scheduled_briefing(self) -> None:
        """At a scheduled shift change, draft a briefing since the last one for review (never sent)."""
        now = datetime.now(timezone.utc)
        slot = due_briefing(now, self.store)
        if slot is None:
            return
        self.store.set_setting(LAST_SCHEDULED_SETTING, slot.isoformat())
        start = period_start("since_last", now, self.store)
        events = [event for event in self.briefing_events("since_last", start)
                  if not (event.statuses and set(event.statuses) == {"ignored"})]
        self.store.save_draft("briefing", self.briefing_text(events, start, now), origin="scheduled")
        self.notify(f"Shift briefing for {slot.strftime('%H%MZ')} drafted: review it in Needs Review", 60_000)
        self._alert_target = ("review", None)
        self.tray.showMessage("S2 Watch: shift briefing ready",
                              f"Drafted for {slot.strftime('%H%MZ')} ({len(events)} events). Review it before sending."
                              "\n(Click to review.)", QSystemTrayIcon.MessageIcon.Information, 15000)
        self.drafts_changed()

    def drafts_changed(self) -> None:
        """Saved briefings and reports changed (the Reports and Needs Review tabs list them)."""
        for view in (getattr(self, "reports_view", None), getattr(self, "review_view", None)):
            if view is not None:
                view.refresh()

    def choose_reports_folder(self) -> None:
        """Configuration → Reports Folder…: where Save writes reports (a subfolder per UTC day)."""
        current = report_files.reports_folder(self.store)
        folder = QFileDialog.getExistingDirectory(self, "Reports folder (a subfolder is made for each UTC day)",
                                                  str(current if current.exists() else current.parent))
        if folder:
            self.store.set_setting(report_files.FOLDER_SETTING, folder)
            self.notify(f"Reports are saved in {folder}")

    def choose_briefing_schedule(self) -> None:
        """Configuration → Briefing Schedule…: UTC times to draft a shift briefing (never sent)."""
        text, accepted = QInputDialog.getText(
            self, "Briefing schedule",
            "At these UTC times S2 Watch drafts a shift briefing (since the last briefing) and puts it in\n"
            "Needs Review. Nothing is sent. Times as HHMM, e.g. \"0545 1745\"; leave empty to turn it off.",
            text=" ".join(briefing_times(self.store.get_setting(BRIEFING_TIMES_SETTING, ""))))
        if not accepted:
            return
        times = briefing_times(text)
        if text.strip() and not times:
            QMessageBox.warning(self, "Briefing schedule", "Write the times as HHMM, e.g. 0545 1745.")
            return
        self.store.set_setting(BRIEFING_TIMES_SETTING, " ".join(times))
        self.notify(f"Shift briefings are drafted at {', '.join(t + 'Z' for t in times)}" if times
                    else "Scheduled shift briefings are off")

    def show_saved_drafts(self) -> None:
        """The Reports tab (it replaced the Saved Reports & Briefings window)."""
        self.reports_view.refresh()
        self.tabs.setCurrentWidget(self.reports_view)

    def open_saved_draft(self, draft_id: int) -> None:
        """Reopen a saved briefing or report in the drafting editor (save updates it)."""
        draft = self.store.get_draft(draft_id)
        if draft is None:
            return
        if draft["kind"] == "briefing":
            self.open_briefing(draft["text"], draft_id, draft["subject"])
            return
        ollama = None
        if self.analysis_mode.checkedAction().data() == "ollama":
            ollama = (self.ollama_endpoint.text().strip() or "http://127.0.0.1:11434",
                      self.ollama_model.text().strip() or "llama3.2")
        dialog = FollowUpDialog(
            None, self.store, self, ollama=ollama, text=draft["text"], js8=self._s2_js8,
            title=f"Saved MAGNET S2 report — {draft['subject']}",
            file_prefix="MAGNET_S2", suggest_fn=draft_s2_assessment,
            suggest_label="Suggest assessment && gaps (Ollama)",
            mark_label="Mark report “Follow-up created”", marked_label="Marked “Follow-up created”",
            callsign=self.store.get_setting("operator.callsign", ""), export=True,
            draft_kind=draft["kind"], draft_id=draft_id, report_id=draft["report_id"], event_id=draft["event_id"],
        )
        if draft["report_id"] is None:
            dialog.mark.setVisible(False)
        dialog.exec()
        if dialog.marked and draft["report_id"] is not None:
            self.apply_report_status([draft["report_id"]], "followup", None)
        self.drafts_changed()

    def draft_followup(self, row: int, report_id: int) -> None:
        self.draft_followup_for_report(report_id)

    def event_summary(self, event_id: int):
        """An event's summary: from a list showing it, else from the last 60 days."""
        found = self.map_events.event_by_id(event_id) or self.events_view.table.event_by_id(event_id)
        if found is None:
            since = datetime.now(timezone.utc) - timedelta(days=60)
            found = next((event for event in self.store.events_since(since) if event.event_id == event_id), None)
        return found

    def ollama_settings(self) -> tuple[str, str]:
        """(endpoint, model) for assessing events: the event assessment model, or the Ollama model."""
        return (self.ollama_endpoint.text().strip() or "http://127.0.0.1:11434",
                self.ollama_assessment_model.text().strip() or self.ollama_model.text().strip() or "llama3.2")

    def current_event_background(self, event_id: int, event=None) -> list[str] | None:
        event = event or self.event_summary(event_id)
        if event is None:
            return None
        return event_background(event, self.store.related_events(event_id), self.nws_alerts,
                                osint_sources.cached_messages(BACKGROUND_KINDS), datetime.now(timezone.utc),
                                self.store.event_hazards(event_id))

    def event_assessment_brief(self, event) -> tuple[str, int]:
        """What Ollama reads to assess an event (an EventSummary): its reports, confirmation and background."""
        reports = self.store.event_reports(event.event_id)
        return event_brief(event, reports, self.current_event_background(event.event_id, event)), len(reports)

    def event_discussion_brief(self, event) -> tuple[str, int]:
        """What Ollama reads to answer questions about an event's assessment."""
        reports = self.store.event_reports(event.event_id)
        return event_brief(event, reports, self.current_event_background(event.event_id, event),
                           DISCUSS_PROMPT), len(reports)

    def draft_followup_for_report(self, report_id: int | None) -> None:
        """Draft a follow-up from a saved report (from the Reports list or an event)."""
        found = self.store.report_first_message(report_id) if report_id is not None else None
        if found is None:
            return
        message, result, official = found
        if result is None:
            result = AnalysisResult(True, "routine", "low", message.raw_content, 0.0)
        info = self.store.report_info(report_id)
        first_seen, last_seen = self.store.report_times(report_id)
        facts = FollowUpFacts(
            message, result, self._official_resolver.resolve(message),
            callsign=self.store.get_setting("operator.callsign", ""),
            region=info.region, state=info.state, copies=info.copies, sources=info.sources,
            first_seen=first_seen, last_seen=last_seen, official=official, note=info.note,
        )
        # The MAGNET S2 report covers the report's whole event (its timeline and sources).
        event_id = self.store.event_of_report(report_id)
        members = self.store.event_reports(event_id) if event_id is not None else None
        background = None
        event = self.event_summary(event_id) if event_id is not None else None
        if event is not None:
            background = self.current_event_background(event_id, event)
        text = s2_followup_report(facts, members, magcon=self.store.get_setting("magcon.status", DEFAULT_MAGCON),
                                  grades=self.sender_grades(), background=background)
        suggest_fn = draft_s2_assessment
        if event is not None and members:
            # The analyst's accepted assessment fills the analytical sections (or else a current
            # proposal not yet reviewed); Suggest runs a fresh one.
            assessment = self.store.accepted_assessment(event_id)
            proposed = self.store.event_assessment(event_id)
            if assessment is None and proposed is not None and proposed.reports == len(members):
                assessment = proposed
            if assessment is not None:
                text = fill_report(text, assessment, members)
            brief = event_brief(event, members, background)

            def suggest_fn(report: str, endpoint: str, model: str, brief=brief, members=members) -> str:
                return fill_report(report, assess_event(brief, len(members), endpoint, model), members)
        ollama = None
        if self.analysis_mode.checkedAction().data() == "ollama":
            ollama = self.ollama_settings()
        dialog = FollowUpDialog(facts, self.store, self, ollama=ollama, text=text, js8=self._s2_js8,
                                title="Draft MAGNET S2 report", file_prefix="MAGNET_S2",
                                suggest_fn=suggest_fn, suggest_label="Suggest assessment (Ollama)",
                                export=True, draft_kind="report", report_id=report_id)
        dialog.exec()
        if dialog.marked:
            self.apply_report_status([report_id], "followup", info.note if info.status == "followup" else None)
        self.drafts_changed()

    def mark_selected_reports(self, status: str) -> None:
        self.mark_reports([report_id for _row, report_id in self.selected_report_rows()], status)

    def mark_reports(self, report_ids: list[int], status: str) -> None:
        if not report_ids:
            return
        note = None  # keep existing notes
        if status == "followup":
            existing = self.store.report_status(report_ids[0])[1] if len(report_ids) == 1 else ""
            text, accepted = QInputDialog.getText(
                self, "Follow-up created",
                f"Optional note for {len(report_ids)} report{'s' if len(report_ids) != 1 else ''} "
                "(e.g. your follow-up report number):", text=existing,
            )
            if not accepted:
                return
            note = text.strip()
        elif status == "":
            note = ""
        self.apply_report_status(report_ids, status, note)

    def edit_selected_note(self) -> None:
        self.edit_note([report_id for _row, report_id in self.selected_report_rows()])

    def edit_note(self, report_ids: list[int]) -> None:
        if not report_ids:
            return
        existing = self.store.report_status(report_ids[0])[1] if len(report_ids) == 1 else ""
        text, accepted = QInputDialog.getText(self, "Report note", "Note:", text=existing)
        if not accepted:
            return
        for report_id in report_ids:
            status = self.store.report_status(report_id)[0]
            self.store.set_report_status([report_id], status, text.strip())
        self.refresh_report_rows(set(report_ids))
        self.analysis.resizeColumnToContents(self.STATUS_COLUMN)
        self.refresh_map_events()            # the note shows at once
        self.events_view.data_changed()

    def apply_report_status(self, report_ids: list[int], status: str, note: str | None) -> None:
        self.store.set_report_status(report_ids, status, note)
        self.refresh_report_rows(set(report_ids))
        self.analysis.resizeColumnToContents(self.STATUS_COLUMN)
        self.metrics_view.data_changed()
        self.refresh_map_events()            # labels show (and pin) at once
        self.events_view.data_changed()

    def refresh_report_rows(self, report_ids: set[int]) -> None:
        for row in range(self.analysis.rowCount()):
            item = self.analysis.item(row, 0)
            report_id = item.data(self.REPORT_ROLE) if item else None
            if report_id is None or int(report_id) not in report_ids:
                continue
            status, note = self.store.report_status(int(report_id))
            self.analysis.item(row, self.STATUS_COLUMN).setText(self.status_text(status, note))
            self.style_report_row(row, status)
            message = item.data(Qt.ItemDataRole.UserRole + 1)
            if isinstance(message, Message):
                self.map_view.set_message_dimmed(message, status == "ignored")
        self.apply_news_rows_limit()

    @staticmethod
    def message_text(message: Message) -> str:
        """The message (a FLMSG form's subject and narrative, not its L01... lines), with the
        digest it came from when it is one item of a digest."""
        label = digest_label(message)
        text = message.raw_content
        if text.lstrip().startswith("CUSTOM_FORM,"):
            text = " ".join(readable_text(message).split())
        return f"{text}  — {label}" if label else text

    def should_alert(self, result: AnalysisResult) -> bool:
        if not result.newsworthy or not self.alerts_enabled.isChecked():
            return False
        return not (self.alert_high_urgency.isChecked() and result.urgency != "high")

    def show_alerts(self, alerts: list[tuple[AnalysisResult, int | None]]) -> None:
        """Desktop alerts for new reports (each with its report id, or None). Clicking the alert
        opens what it is about: one report's event, or the Needs Review list for several."""
        if not alerts:
            return
        high = any(result.urgency == "high" for result, _report in alerts)
        icon = QSystemTrayIcon.MessageIcon.Warning if high else QSystemTrayIcon.MessageIcon.Information
        for _result, report_id in alerts:
            event_id = self.store.event_of_report(report_id) if report_id is not None else None
            if event_id is not None and event_id not in self.alerted_events:
                self.alerted_events.append(event_id)
        del self.alerted_events[:-500]
        self.review_data_changed()
        if len(alerts) == 1:
            result, report_id = alerts[0]
            event_id = self.store.event_of_report(report_id) if report_id is not None else None
            self._alert_target = ("event", event_id) if event_id is not None else ("report", report_id)
            drill = "EXERCISE · " if result.summary.upper().startswith("EXERCISE") else ""
            self.tray.showMessage(f"S2 Watch: {drill}{result.category.replace('_', ' ').title()}",
                                  f"{result.summary}\n(Click to open.)", icon, 10000)
            return
        self._alert_target = ("review", None)
        if len(alerts) <= 3:
            text = "\n".join(f"• {result.summary}" for result, _report in alerts)
        else:   # a backlog can hold hundreds of newsworthy messages; summarise instead of flooding
            text = f"Categories: {', '.join(sorted({result.category for result, _report in alerts}))}."
        self.tray.showMessage(f"S2 Watch: {len(alerts)} newsworthy messages", f"{text}\n(Click to review them.)",
                              icon, 10000)

    # -- the S2 Watch network ----------------------------------------------------------------

    def open_network_dialog(self) -> None:
        if self._network_dialog is None:
            self._network_dialog = NetworkDialog(self.network, self.format_display_time, self)
        self._network_dialog.show()
        self._network_dialog.raise_()
        self._network_dialog.activateWindow()

    def update_messages_tab(self) -> None:
        """The Messages tab shows while the network and its messages are switched on."""
        index = self.tabs.indexOf(self.messages_view)
        self.tabs.setTabVisible(index, self.network.enabled and self.network.messaging)

    def network_messages_arrived(self, arrived: list) -> None:
        senders = sorted({sender for sender, _text in arrived})
        text = f"New message from {', '.join(senders)}" if len(arrived) == 1 else \
            f"{len(arrived)} new messages from {', '.join(senders)}"
        self.notify(text, 15000)
        reading = self.isActiveWindow() and self.tabs.currentWidget() is self.messages_view
        if not reading and self.tray.isVisible():
            self._alert_target = ("messages", senders[0])
            preview = arrived[-1][1].replace("\n", " ")
            self.tray.showMessage(text, preview[:200], QSystemTrayIcon.MessageIcon.Information, 15000)

    def alert_clicked(self) -> None:
        """The latest desktop alert was clicked: bring S2 Watch forward on what it was about."""
        self.show_from_tray()
        kind, value = self._alert_target
        if kind == "messages":
            self.tabs.setCurrentWidget(self.messages_view)
            self.messages_view.open_conversation(value)
        elif kind == "event" and value is not None:
            self.open_event(value)
        elif kind == "report" and value is not None:
            self.show_reports([value])
        else:
            self.open_review()

    def open_review(self) -> None:
        """What needs the operator: the Needs Review tab."""
        review = getattr(self, "review_view", None)
        if review is not None:
            self.tabs.setCurrentWidget(review)
        else:
            self.tabs.setCurrentWidget(self.events_view)

    def open_event(self, event_id: int) -> None:
        """Show an event on the Events tab, selected with its details, even when its filters hide it."""
        self.tabs.setCurrentWidget(self.events_view)
        if not self.events_view.open_event(event_id):
            self.notify("That event no longer exists (it may have been merged into another).")

    # -- Needs Review ----------------------------------------------------------------------

    def review_items(self) -> list:
        now = datetime.now(timezone.utc)
        events = [event for event in self.store.events_since(now - timedelta(hours=48)) if world.event_covered(event)]
        drills = [event.event_id for event in events if event.exercise]
        digest_of = self.store.event_digests(drills) if drills else {}
        self.update_exercise_marker()
        # Outside an exercise its traffic is hidden: no exercise items at all.
        quiet_drills = None if self.exercise_in_progress() else []
        return review_items(now, events, self.store.reviews_done(), alerted=self.alerted_events, digest_of=digest_of,
                            exercise_messages=quiet_drills,
                            proposals=self.store.proposed_assessments(),
                            event_lookup=lambda ids: self.store.events_since(None, event_ids=ids),
                            misses=self.misses_view.current_misses(), drafts=self.store.list_drafts(),
                            concern_of=self.event_concern, moved=self.moved_sources())

    def source_paths(self) -> dict:
        """The source applications' database fields, by application."""
        return {"MagCommstat": self.magcommstat_path, "Commstat": self.commstat_path,
                "JS8SuperSpotter": self.superspotter_path, "VarAC": self.varac_path}

    def moved_sources(self) -> list:
        """Sources whose database stopped changing while a newer copy is in use (checked at most
        every 10 minutes: it looks through the folders beside each database)."""
        from s2_watch.source_check import moved_sources

        now = datetime.now(timezone.utc)
        checked, found = getattr(self, "_moved_sources", (None, []))
        if checked is None or now - checked >= timedelta(minutes=10):
            paths = {name: field.text().strip() for name, field in self.source_paths().items()}
            found = moved_sources(paths, now)
            for source in found:
                if source.newer not in getattr(self, "_moved_noticed", set()):
                    self._moved_noticed = getattr(self, "_moved_noticed", set()) | {source.newer}
                    self.notify(f"{source.application} isn't being read: a newer database is in use at "
                                f"{source.newer} (Needs Review)", 30_000)
            self._moved_sources = (now, found)
        return found

    def use_moved_source(self, source) -> None:
        """Read a source's newer database from now on (as if it were entered in Configuration → Sources…)."""
        self.source_paths()[source.application].setText(source.newer)
        self._moved_sources = (None, [])
        self.connect_js8call()          # saves every source's settings and reads them again
        self.notify(f"{source.application}: now reading {source.newer}")

    def situation_html(self) -> str:
        """The Needs Review side panel: open events by concern level."""
        now = datetime.now(timezone.utc)
        since = now - timedelta(hours=int(self.review_duration.currentData()))
        events = [event for event in self.store.events_since(since)
                  if world.event_covered(event) and event.closed_at is None]
        return situation_summary(events, now, self.focus_regions, self.event_trends(events))

    def event_trends(self, events) -> dict[int, str]:
        return {event.event_id: accepted.trend for event in events
                if (accepted := self.store.accepted_assessment(event.event_id)) is not None}

    def review_data_changed(self) -> None:
        review = getattr(self, "review_view", None)
        if review is not None:
            review.data_changed()

    def review_act(self, item, which: str) -> None:
        """A Needs Review item's button: open it (and take it off the list), or hide it."""
        if which == "secondary":
            if item.kind == "miss":
                self.misses_view.dismiss_miss(item.target)
            else:
                self.store.review_done(item.key)
        elif item.kind == "exercise" and isinstance(item.target, tuple):     # several events, or reports
            self.store.review_done(item.key)
            what, ids = item.target
            if what == "reports":
                self.show_reports(list(ids))
            else:
                self.show_exercise_events(list(ids))
        elif item.kind in ("new", "single", "exercise"):
            self.store.review_done(item.key)
            self.open_event(item.target)
        elif item.kind == "assessment":
            self.open_event(item.target)
            detail = self.events_view.detail
            if detail.current is not None and detail.current.event_id == item.target:
                detail.review_proposal()
        elif item.kind == "miss":
            self.misses_view.add_miss(item.target)
        elif item.kind == "source":
            self.use_moved_source(item.target)
        else:      # a briefing or draft
            self.store.review_done(item.key)
            self.open_saved_draft(item.target)
        self.review_view.refresh()

    def assessment_ready(self, event_id: int) -> None:
        """Ollama finished an assessment: say so (it waits in Needs Review)."""
        event = self.store.event_by_id(event_id)
        if self.store.event_assessment(event_id) is None or event is None:
            return     # it failed: the event's panel says why
        self.notify(f"AI assessment ready: {event.title}. Review it in Needs Review.", 30_000, event_id)
        self._alert_target = ("event", event_id)
        if not self.isActiveWindow():
            self.tray.showMessage("S2 Watch: AI assessment ready", f"{event.title}\n(Click to review it.)",
                                  QSystemTrayIcon.MessageIcon.Information, 10000)
        self.review_data_changed()

    def open_event_under_map(self, event_id: int) -> None:
        """Show an event in the list under the map with its details, or beside it with a note when
        the watch period or row limit leaves it out."""
        self.set_news_mode("events")
        if self.map_events.select_event(event_id):
            return
        event = self.store.event_by_id(event_id)
        if event is None:
            self.notify("That event no longer exists (it may have been merged into another).")
            return
        self.map_events.clearSelection()
        self.map_event_detail.open_event(
            event, f"Not in the list under the map: outside the watch period ({self.review_duration.currentText()}) "
                   "or past its row limit. Shown here anyway.")

    def remember_marker_report(self, message: Message, report_id: int) -> None:
        self._message_reports[str(id(message))] = report_id
        if len(self._message_reports) > 100_000:      # oldest first: forget the oldest half
            for key in list(self._message_reports)[:50_000]:
                del self._message_reports[key]

    def marker_report(self, message_id: str) -> int | None:
        """The report a map marker's message belongs to."""
        report_id = self._message_reports.get(message_id)
        if report_id is not None:
            return report_id
        for row in range(self.analysis.rowCount()):
            item = self.analysis.item(row, 0)
            message = item.data(Qt.ItemDataRole.UserRole + 1) if item else None
            if isinstance(message, Message) and str(id(message)) == message_id:
                report_id = item.data(self.REPORT_ROLE)
                return int(report_id) if report_id is not None else None
        return None

    def show_marker_reports(self, message_id: str) -> None:
        report_id = self.marker_report(message_id)
        if report_id is None:
            self.notify("This marker is a station or routine traffic: it has no report.")
            return
        event_id = self.store.event_of_report(report_id)
        self.show_reports(self.event_report_ids(event_id) if event_id is not None else [report_id])

    def focus_analysis_message(self, row: int, _column: int) -> None:
        item = self.analysis.item(row, 0)
        message = item.data(Qt.ItemDataRole.UserRole + 1) if item else None
        if isinstance(message, Message):
            self.map_view.focus_message(message)

    def select_analysis_message(self, message_id: str) -> None:
        """A map marker was clicked: open its report's event under the map (looked up in the
        database, so it opens though the list leaves it out), or else select the report."""
        report_id = self.marker_report(message_id)
        event_id = self.store.event_of_report(report_id) if report_id is not None else None
        for row in range(self.analysis.rowCount()):      # the report row too, for the Reports view
            item = self.analysis.item(row, 0)
            if item is not None and report_id is not None and item.data(self.REPORT_ROLE) == report_id:
                self.analysis.selectRow(row)
                self.analysis.scrollToItem(item)
                break
        if event_id is not None:
            self.open_event_under_map(event_id)
        elif report_id is None:
            self.notify("This marker is a station or routine traffic, not a report: double-click it for the "
                        "message text.")

    def alert_settings_changed(self) -> None:
        self.store.set_setting("alerts.enabled", "1" if self.alerts_enabled.isChecked() else "0")
        self.store.set_setting(
            "alerts.high_urgency_only",
            "1" if self.alert_high_urgency.isChecked() else "0",
        )

    def show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_from_tray()

    def quit_from_tray(self) -> None:
        self.close()

    def search_history(self) -> None:
        self.history.clear()
        rows = self.store.search_history(
            text=self.history_search.text().strip(),
            category=str(self.history_category.currentData()),
            urgency=str(self.history_urgency.currentData()),
            newsworthy_only=self.history_newsworthy.isChecked(),
        )
        for received_at, application, form_name, content, category, confidence, sender in rows:
            confidence_text = f"{confidence:.0%}" if confidence is not None else "n/a"
            source = f"{application} from {sender}" if sender else application
            self.history.addItem(
                f"[{self.format_display_time(received_at)}] {source} | {form_name or 'unassigned'} | "
                f"{category or 'unanalyzed'} | {confidence_text} | {content}"
            )
        if hasattr(self, "history_count"):
            words = self.history_search.text().strip()
            self.history_count.setText(f"{len(rows)} message{'s' if len(rows) != 1 else ''}"
                                       + (f" match “{words}”" if words else ""))

    def restore_window_state(self) -> None:
        geometry = self.store.get_setting("ui.geometry")
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode()))
        # Column layouts are keyed by the column list, so a release that adds columns starts fresh.
        header = self.store.get_setting(self.analysis_header_key())
        if header:
            self.analysis.horizontalHeader().restoreState(QByteArray.fromBase64(header.encode()))

    def analysis_header_key(self) -> str:
        return "ui.newsworthiness_columns." + "-".join(column[:3] for column in self.ANALYSIS_COLUMNS)

    def save_window_state(self) -> None:
        self.store.set_setting("ui.geometry", bytes(self.saveGeometry().toBase64()).decode())
        self.store.set_setting(self.analysis_header_key(),
                               bytes(self.analysis.horizontalHeader().saveState().toBase64()).decode())

    def closeEvent(self, event) -> None:
        self.save_window_state()
        self.timer.stop()
        self.nws_poller.set_enabled(False)
        self.aircraft_poller.set_enabled(False)
        # The polling thread owns the adapters and its own database connection.
        self._worker.request_stop()
        QMetaObject.invokeMethod(self._worker, "stop", Qt.ConnectionType.BlockingQueuedConnection)
        self._worker_thread.quit()
        self._worker_thread.wait(5000)
        self.missed_scanner.stop()
        self.network.shutdown()
        self.tray.hide()
        self.store.close()
        event.accept()
        # Open settings windows would otherwise keep the application alive.
        QApplication.quit()
