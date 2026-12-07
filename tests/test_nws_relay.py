"""NWS alerts relayed over APRS ("Flash Flood Warning:Coffee till 2026-12-06T1830"): placed in
their county, titled by the hazard there, one event per county however often updated (0.66.5)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from s2_watch import nws_relay
from s2_watch.analysis.base import AnalysisResult, NewsAnalyzer
from s2_watch.analysis.ollama import HybridNewsAnalyzer
from s2_watch.analysis.rules import RuleBasedNewsAnalyzer
from s2_watch.analysis.summary import summarize
from s2_watch.events import incident_key, key_terms, place_from_locations, report_hazards
from s2_watch.locating import LocationResolver
from s2_watch.models import Message
from s2_watch.storage import SQLiteStore

START = datetime(2026, 12, 6, 15, tzinfo=timezone.utc)


def bulletin(text: str, minutes: int = 0, sender: str = "KM4ACK") -> Message:
    return Message("APRS", f'{sender}: BLN4: "{text}"', received_at=START + timedelta(minutes=minutes),
                   fields={"type": "BULLETIN", "sender": sender, "station": sender, "bulletin": "BLN4"})


def test_a_relayed_alert_is_titled_and_placed_by_its_county() -> None:
    nws_relay._STATES.clear()
    rules, resolver = RuleBasedNewsAnalyzer(), LocationResolver()
    # A county named with its state; then one without ("Coffee" is in TN, AL and GA).
    for text in ("Flood Watch:Coffee,TN till 2026-12-07T0000", "Flash Flood Warning:Coffee till 2026-12-06T1830"):
        message = bulletin(text)
        result = rules.analyze(message)
        locations = resolver.resolve(message)
        assert [location.label for location in locations] == ["Coffee County, TN"]
        assert summarize(message, result, locations) == "Flooding in Coffee County, TN"
        assert incident_key(message) == "nws:flood:47031"
    assert nws_relay.relay(bulletin("Tornado Warning:Bedford till 2026-12-06T1015")).title == \
        "Tornado threat in Bedford County, TN"
    # Another station that never named its state: an ambiguous county stays unplaced.
    assert nws_relay.relay(bulletin("Flash Flood Warning:Coffee till 2026-12-06T1830", sender="N0ONE")).county is None
    assert nws_relay.relay(Message("APRS", "KM4ACK: net tonight till 2100", fields={"type": "BULLETIN"})) is None


def test_the_model_does_not_retitle_a_relayed_alert() -> None:
    class Model(NewsAnalyzer):
        name = "fake-model"

        def analyze(self, message, hint=None):
            return AnalysisResult(True, "Infrastructure", "medium", "Coffee", 0.9)

    result = HybridNewsAnalyzer(Model(), RuleBasedNewsAnalyzer()).analyze(
        bulletin("Flash Flood Warning:Coffee till 2026-12-06T1830"))
    assert result.category == "Climate / Environment"


def test_one_event_per_county_and_hazard_whatever_the_end_time(tmp_path: Path) -> None:
    nws_relay._STATES.clear()
    store = SQLiteStore(tmp_path / "s2.db")
    rules, resolver = RuleBasedNewsAnalyzer(), LocationResolver()
    # A storm report nearby already formed an event: the alerts don't join it.
    texts = [("NWS storm report: flash flooding 1 S Manchester, Coffee County TN, water over road", 0),
             ("Flood Watch:Coffee,TN till 2026-12-07T0000", 5),
             ("Flash Flood Warning:Coffee till 2026-12-06T1630", 20),
             ("Flash Flood Warning:Coffee till 2026-12-06T1830", 140),
             ("Flash Flood Warning:Bedford,TN till 2026-12-06T1830", 150)]
    events = []
    for text, minutes in texts:
        message = bulletin(text, minutes)
        result = rules.analyze(message)
        locations = resolver.resolve(message)
        from dataclasses import replace

        result = replace(result, summary=summarize(message, result, locations))
        message_id = store.save_message(message, f"key-{minutes}")
        store.save_analysis(message_id, result, rules.name)
        report = store.assign_report(message_id, message, result)
        words = f"{message.raw_content} {result.summary}"
        events.append(store.assign_event(report.report_id, result.category, report_hazards(words),
                                         place_from_locations(locations), result.summary, incident_key(message),
                                         key_terms(words)))
    assert events[1] == events[2] == events[3] and len({events[0], events[1], events[4]}) == 3
    titles = dict(store.connection.execute("SELECT id, title FROM events").fetchall())
    assert titles[events[1]] == "Flooding in Coffee County, TN"
    assert titles[events[4]] == "Flooding in Bedford County, TN"
    store.close()


def test_an_event_placed_only_by_a_foreign_country_follows_the_coverage() -> None:
    from s2_watch import world
    from s2_watch.events import EventSummary

    def event(title, state, sources=("OSINT",)):
        return EventSummary(1, title, "Civil Unrest", state, None, START, START, 1, sources, "medium", "", None)

    world.set_coverage(["us"])
    try:
        assert not world.event_covered(event("Protest — Iran", "Iran"))
        assert world.event_covered(event("Protest — Ohio", "OH"))
        assert not world.event_covered(event("Invasion — Russia", "Russia", ("MagCommstat",)))   # the net's too (0.66.6)
        assert world.event_covered(event("Travel advisory — Russia · Level 4: Do Not Travel", "Russia"))
    finally:
        world.set_coverage(["us"])


def test_radio_traffic_placed_abroad_hides_with_the_coverage() -> None:
    from s2_watch import world
    from s2_watch.radio_traffic import RadioItem

    world.set_coverage(["us"])
    try:
        message = Message("MagCommstat", "RFI 4547 - strikes on Ukrainian energy facilities")
        assert not RadioItem("a", message, state="Ukraine").covered
        assert RadioItem("b", message, state="TN").covered
        assert RadioItem("c", message).covered                 # placed nowhere: shown
        world.set_coverage(["us", "europe"])
        assert RadioItem("a", message, state="Ukraine").covered
    finally:
        world.set_coverage(["us"])


def test_a_lowercase_or_is_not_oregon() -> None:
    resolver = LocationResolver()
    text = "a long cold snap plus large-scale strikes, or a shortage of air-defense missiles in Ukraine"
    assert [location.label for location in resolver.resolve(Message("MagCommstat", text))] == ["Ukraine"]
    assert [location.label for location in resolver.resolve(Message("MagCommstat", "FLOODING IN PORTLAND, OR"))] == \
        ["Portland, OR"]
