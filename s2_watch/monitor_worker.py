"""Background polling, so slow sources, backlogs and AI analysis never freeze the window.

The worker lives on its own QThread with its own SQLite connection. Each second it
reads the adapters, matches watch forms, analyses and saves matches, and works out
where each message is on the map (including any network geocoding). Results reach
the window in batches through the ``batch_ready`` signal.
"""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from s2_watch.analysis.base import AnalysisResult, NewsAnalyzer
from s2_watch.analysis.ollama import readable_text
from s2_watch.analysis.summary import is_placeholder_summary, summarize
from s2_watch.events import incident_key, incident_marks, key_terms, national_marks, place_from_locations, place_title, report_hazards
from s2_watch.exercise import mark_exercise
from s2_watch.geocoding import NominatimGeocoder
from s2_watch.locating import LocationResolver, ResolvedLocation
from s2_watch.models import Message, WatchForm
from s2_watch.monitoring import Monitor, analyzer_name
from s2_watch.nws_relay import learn_from, relay
from s2_watch.overlays import CoverageTracker
from s2_watch.storage import OFFICIAL_SENDERS, ReportInfo, SQLiteStore

BATCH_SIZE = 200


def closing_text(message: Message) -> str:
    """The words that may close a report's event ("power restored"): radio and official
    reports only. News headlines don't: "suspects arrested" is often where a story starts."""
    if (message.source_application == "OSINT" and message.fields.get("sender", "") not in OFFICIAL_SENDERS
            and message.fields.get("official") != "1"):
        return ""
    return readable_text(message)


@dataclass
class MonitorConfig:
    adapters: list = field(default_factory=list)
    forms: list[WatchForm] = field(default_factory=list)
    analyzer: NewsAnalyzer | None = None
    geocoding: bool = False
    # Show the saved reports seen since this time first, before the sources are read.
    preload_since: datetime | None = None
    preload_limit: int = 1000
    exercise_in_progress: bool = False   # exercise traffic is news (marked EXERCISE)


@dataclass
class ProcessedMessage:
    message: Message
    result: AnalysisResult | None
    locations: list[ResolvedLocation]
    report: ReportInfo | None = None
    preloaded: bool = False   # from the database at launch, not read from a source just now


class MonitorWorker(QObject):
    batch_ready = Signal(object)  # list[ProcessedMessage]
    events_changed = Signal()     # reports were grouped into events (the Events tab refreshes)
    coverage_ready = Signal(object)  # list[dict] from CoverageTracker.snapshot()

    def __init__(self, database_path: str) -> None:
        super().__init__()
        self.database_path = database_path
        # Receives each message no watch form kept (the background missed-news check).
        self.unmatched_sink = None
        self.store: SQLiteStore | None = None
        self.monitor: Monitor | None = None
        self.adapters: list = []
        self.resolver = LocationResolver()
        self._batch: list[ProcessedMessage] = []
        self.coverage = CoverageTracker()
        self._timer: QTimer | None = None

    @Slot()
    def start(self) -> None:
        self.store = SQLiteStore(self.database_path)
        self.resolver.set_corrections(self.store.place_corrections())
        learn_from(self.store)      # the states each station's relayed NWS alerts name
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.poll)
        self._timer.start(1000)
        self._coverage_timer = QTimer(self)
        self._coverage_timer.timeout.connect(self._emit_coverage)
        self._coverage_timer.start(30_000)
        QTimer.singleShot(0, self._group_earlier_reports)

    def _group_earlier_reports(self) -> None:
        """Put the last 30 days' newsworthy reports that aren't in an event yet into events
        (all of them the first time, after that only stragglers)."""
        if not self.store:
            return
        since = datetime.now(timezone.utc) - timedelta(days=30)
        grouped = 0
        # Once: an airport's ground stops weeks apart were one event, and coverage of one
        # nationwide ground stop was split (before 0.61.7). Those events are formed again below.
        if self.store.get_setting("migrations.ground_stops") != "1":
            self.store.ungroup(since, lambda incident, text: incident.startswith("airport:")
                               or bool(national_marks(text)))
            from s2_watch.analysis.rules import RuleBasedNewsAnalyzer

            rules = RuleBasedNewsAnalyzer()
            self.store.raise_to_high(lambda message: bool(national_marks(message.raw_content))
                                     and rules.analyze(message).urgency == "high")
            self.store.set_setting("migrations.ground_stops", "1")
        # Once: power outages were grouped with anything nearby (a gas leak, a water main break)
        # and stories with no place into one "Without power" event, and advertisements were news
        # (before 0.65.0). Ads become routine (kept in Reports and History); outages are grouped again.
        if self.store.get_setting("migrations.power_outages") != "1":
            from s2_watch.outages import not_news, power_outage

            self.store.make_routine(lambda message: not_news(message.raw_content))
            self.store.ungroup(since, lambda _incident, text: power_outage(text))
            self.store.set_setting("migrations.power_outages", "1")
        # Once: one aircraft's loss told twice ("F-16 ... goes down near Strait of Hormuz", "U.S. F-16 SHOT
        # DOWN NEAR IRAN") formed two events, "Cold War" made a story winter weather, and "F-16 shot down"
        # was a shooting of 16 (before 0.66.3). Such events are formed again.
        if self.store.get_setting("migrations.designators") != "1":
            import re

            named = re.compile(r"\b(?:F|FA|B|MQ|RQ|AH|UH|CH|MH|KC|SU|MIG)\s?\d{1,3}[A-Z]?\b|\bCOLD WAR\b|\bSHOT DOWN\b")
            self.store.ungroup(since, lambda _incident, text: bool(named.search(text)))
            self.store.set_setting("migrations.designators", "1")
        # Once: relayed NWS alerts ("Flash Flood Warning:Bedford till ...") were titled by the model
        # ("Bedford"), placed nowhere and made a new event each update (before 0.66.5). They are read
        # again by their own line and grouped by county.
        if self.store.get_setting("migrations.nws_relay") != "1":
            from s2_watch.analysis.rules import RuleBasedNewsAnalyzer

            rules = RuleBasedNewsAnalyzer()

            def restated(message):
                result = rules.analyze(message)
                return replace(result, summary=summarize(message, result, self.resolver.resolve(message)))

            texts = self.store.restate_analyses(since, lambda message: relay(message) is not None, restated)
            self.store.ungroup(since, lambda _incident, text: text in texts)
            self.store.set_setting("migrations.nws_relay", "1")
        for report_id, message, category, summary in self.store.reports_needing_events(since):
            locations = self.resolver.resolve(message)
            text = f"{readable_text(message)} {summary}"
            self.store.assign_event(report_id, category, report_hazards(text), place_from_locations(locations),
                                    place_title(summary or message.raw_content[:120], locations), incident_key(message),
                                    key_terms(text), closing_text(message), incident_marks(text))
            grouped += 1
        # Once: events saved without a place that the towns list (0.53.0) can now place. Offline
        # only: the online geocoder would take an hour of spaced requests for a backlog this size.
        if self.store.get_setting("migrations.place_towns") != "1":
            offline = LocationResolver()
            offline.set_corrections(self.store.place_corrections())
            for event_id, report_id, message in self.store.unplaced_events(since):
                location = next(iter(offline.resolve(message)), None)
                if location is not None:
                    self.store.place_event(event_id, report_id, location)
            self.store.set_setting("migrations.place_towns", "1")
        # Once: events placed nowhere, or in a state only by a word ("strikes, or a shortage" was
        # Oregon), whose words now name a country ("Ukrainian energy facilities", 0.66.6): placed
        # there, so the coverage can hide them.
        if self.store.get_setting("migrations.place_abroad") != "1":
            from s2_watch.locating import load_gazetteer

            offline = LocationResolver()
            offline.set_corrections(self.store.place_corrections())
            us_states = load_gazetteer().state_names
            for event_id, report_id, message in self.store.unplaced_events(since, states_too=True):
                location = next(iter(offline.resolve(message)), None)
                if location is None or location.region or location.state in us_states:
                    continue      # still nowhere, or in the U.S. (a state stays as it was)
                self.store.place_event(event_id, report_id, location)
            self.store.set_setting("migrations.place_abroad", "1")
        # Once: crime stories of one incident told in different words, split before 0.54.0.
        if self.store.get_setting("migrations.incident_marks") != "1":
            grouped += self.store.regroup_incidents(
                since, lambda message, title: incident_marks(f"{readable_text(message)} {title}"))
            self.store.set_setting("migrations.incident_marks", "1")
        # Once: sports stories taken for crime ("hot shooting night", before 0.61.6). The keyword
        # rules judge news stories; saved results would otherwise be reused when they are read again.
        if self.store.get_setting("migrations.sports_play") != "1":
            from s2_watch.analysis.rules import RuleBasedNewsAnalyzer, sports_play

            rules = RuleBasedNewsAnalyzer()
            grouped += self.store.make_routine(
                lambda message: sports_play(message.raw_content, " ".join(
                    message.fields.get(key, "") for key in ("outlet", "sender")))
                and not rules.analyze(message).newsworthy)
            self.store.set_setting("migrations.sports_play", "1")
        # Once: events whose all-clear arrived before events could close (before 0.28).
        if self.store.get_setting("migrations.history_all_clear") != "1":
            grouped += self.store.close_events_from_history(since)
            self.store.set_setting("migrations.history_all_clear", "1")
        if grouped:
            self.events_changed.emit()

    @Slot(object)
    def configure(self, config: MonitorConfig) -> None:
        for adapter in self.adapters:
            if not any(adapter is new for new in config.adapters):
                adapter.close()
        self.adapters = list(config.adapters)
        if self.store:
            self.resolver.set_corrections(self.store.place_corrections())   # the operator's latest fixes
        self.resolver.geocoder = (
            NominatimGeocoder(self.store.get_geocode, self.store.set_geocode)
            if config.geocoding and self.store else None
        )
        self.monitor = Monitor(
            self.adapters, config.forms, self.store, self._matched, config.analyzer, self._analysed,
            self._saved, self.coverage.add, on_unmatched=self._unmatched,
            exercise_in_progress=config.exercise_in_progress,
        ) if self.adapters and self.store else None
        if self.store and config.preload_since is not None:
            self._preload(config)

    def _preload(self, config: MonitorConfig) -> None:
        """Send the saved reports in the watch period, so the window doesn't depend on the
        sources still having them (a feeder offline, a revised OSINT item, a restart)."""
        forms = [form for form in config.forms if form.enabled]
        batch = []
        for report_id, message, result in self.store.recent_reports(config.preload_since, config.preload_limit):
            if result is None or not any(form.matches(message) for form in forms):
                continue
            result = mark_exercise(message, result, config.exercise_in_progress)
            locations = self.resolver.resolve(message)
            batch.append(ProcessedMessage(message, result, locations, self.store.report_info(report_id), preloaded=True))
        if batch:
            batch.reverse()   # oldest first, like a source's backlog
            self.batch_ready.emit(batch)

    @Slot()
    def poll(self) -> None:
        if not self.monitor:
            return
        try:
            self.monitor.poll()
        finally:
            self._flush()
            if self.coverage.changed and self.coverage.cells and not getattr(self, "_coverage_sent", False):
                self._emit_coverage()  # show the first coverage right after the backlog, not 30 s later

    def _emit_coverage(self) -> None:
        if self.coverage.changed:
            self._coverage_sent = True
            self.coverage_ready.emit(self.coverage.snapshot())

    def request_stop(self) -> None:
        """Called from the window's thread so a poll in progress ends at the next message.

        Used before shutting down and before a re-scan, which re-reads everything anyway.
        """
        monitor = self.monitor
        if monitor:
            monitor.cancelled = True

    @Slot()
    def stop(self) -> None:
        if self._timer:
            self._timer.stop()
            self._coverage_timer.stop()
        for adapter in self.adapters:
            adapter.close()
        self.adapters = []
        self.monitor = None
        if self.store:
            self.store.close()
            self.store = None

    def _unmatched(self, message: Message) -> None:
        sink = self.unmatched_sink
        if sink is not None:
            sink(message)

    def _matched(self, message: Message) -> None:
        # A whole digest gets no markers of its own: its items carry their own places.
        locations = [] if message.fields.get("digest_parent") else self.resolver.resolve(message)
        self._batch.append(ProcessedMessage(message, None, locations))
        if self.monitor and self.monitor.analyzer is None and len(self._batch) >= BATCH_SIZE:
            self._flush()

    def _saved(self, message_id: int, message: Message, result: AnalysisResult | None) -> None:
        if not self._batch or self._batch[-1].message is not message:
            return
        processed = self._batch[-1]
        if result is not None and (is_placeholder_summary(message, result.summary) or relay(message) is not None):
            # The offline analyzer's summary repeats the message; write a headline instead
            # (an AI analyzer's own summary is kept).
            result = replace(result, summary=summarize(message, result, processed.locations))
            self.store.save_analysis(message_id, result, analyzer_name(self.monitor.analyzer if self.monitor else None))
        processed.result = result
        # The report's area: the most specific location's state and MARS region.
        area = next((location for location in processed.locations if location.state or location.region), None)
        processed.report = self.store.assign_report(
            message_id, message, result,
            state=area.state or "" if area else "",
            region=area.region if area else None,
        )
        if result is not None and result.newsworthy:
            text = f"{readable_text(message)} {result.summary}"
            self.store.assign_event(
                processed.report.report_id, result.category, report_hazards(text),
                place_from_locations(processed.locations), place_title(result.summary, processed.locations),
                incident_key(message), key_terms(text),
                closing_text(message), incident_marks(text),
            )

    def _analysed(self, message: Message, result: AnalysisResult) -> None:
        # _saved has already stored the result, with its headline summary.
        if self._batch and self._batch[-1].message is message and self._batch[-1].result is None:
            self._batch[-1].result = result
        if len(self._batch) >= BATCH_SIZE:
            self._flush()

    def _flush(self) -> None:
        if self._batch:
            batch, self._batch = self._batch, []
            self.batch_ready.emit(batch)
