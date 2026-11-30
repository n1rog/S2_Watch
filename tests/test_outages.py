"""Power outages: found and counted, placed by a utility's name or a state's code, grouped with
other outages only, and named after where most of them are."""

import json
from datetime import datetime, timedelta, timezone

from s2_watch.analysis.base import AnalysisResult
from s2_watch.analysis.rules import RuleBasedNewsAnalyzer
from s2_watch.dedup import report_text
from s2_watch.events import Place, incident_marks, key_terms
from s2_watch.locating import LocationResolver
from s2_watch.models import Message
from s2_watch.outages import customers_out, not_news, outage_title, power_outage, power_restored, utility_place
from s2_watch.storage import SQLiteStore

T0 = datetime(2026, 11, 27, 14, 0, tzinfo=timezone.utc)
NOWHERE = Place(None, None, "", "", None)


def test_outage_stories_are_found_and_counted() -> None:
    assert power_outage("62K remain without power after Maryland Thanksgiving storm")
    assert power_outage("Schuylkill County power outages climb to 9,635 Friday morning")
    assert not power_outage("Water main break causing outages in Sherman")
    assert not power_outage("NFL TV blackout lifted for Sunday's game")
    assert customers_out("62K remain without power") == 62_000
    assert customers_out("More Than 84,000 Without Power In MD") == 84_000
    assert customers_out("MORE THAN 700 000 PEOPLE REMAINED WITHOUT POWER") == 700_000
    assert customers_out("Thanksgiving storm leaves half a million without power") == 500_000
    assert customers_out("Schuylkill County power outages climb to 9,635") == 9_635
    # The number still out, not the peak; a percentage or a year is no count.
    assert customers_out("PECO says 34,000 remain without power after storm knocked out service to 225,000 customers") \
        == 34_000
    assert customers_out("Pepco says 90% of power outages will be restored by Saturday night") is None
    assert customers_out("Oncor reports more than 2,000 without power in south Tyler") == 2_000
    assert customers_out("Thousands without power after storm") is None


def test_restored_means_power_is_back_not_that_it_will_be() -> None:
    assert power_restored("Power restored to nearly 2,000 people after Black Friday outage in Tyler")
    assert power_restored("Crews restored power to most of Ballwin overnight")
    assert not power_restored("Power will be restored by Saturday, Pepco says")
    assert not power_restored("Thousands wait until power is restored")


def test_adverts_and_blog_posts_are_not_news() -> None:
    advert = "Preparing for a nor'easter power outage? Shop these Black Friday generator deals"
    blog = "Blog: The promise of using your EV to ride out a power outage"
    assert not_news(advert) and not_news(blog)
    assert not not_news("Thousands without power after nor'easter")
    rules = RuleBasedNewsAnalyzer()
    for text in (advert, blog):
        assert not rules.analyze(Message("OSINT", text, fields={"type": "NEWS"})).newsworthy


def test_a_utility_says_where_an_outage_story_is() -> None:
    assert utility_place("PECO SAYS 34,000 REMAIN WITHOUT POWER")[0] == "PA"
    assert utility_place("FREE WATER, ICE AVAILABLE TO JCP&L CUSTOMERS WITHOUT POWER")[0] == "NJ"
    assert utility_place("PECO EARNINGS BEAT FORECASTS") is None          # not an outage story
    resolver = LocationResolver()

    def where(text):
        return [(location.level, location.label) for location in
                resolver.resolve(Message("OSINT", text, fields={"type": "NEWS"}))]

    assert where("PECO says 34,000 remain without power after Thanksgiving storm") == [
        ("county", "PECO area (Philadelphia, PA)")]
    assert where("Oncor reports more than 2,000 without power in south Tyler") == [("city", "Tyler, TX")]
    assert where("Free water, ice available to JCP&L customers without power") == [("state", "New Jersey")]


def test_a_state_code_on_its_own_places_a_headline() -> None:
    resolver = LocationResolver()

    def where(text):
        return [location.label for location in resolver.resolve(Message("OSINT", text, fields={"type": "NEWS"}))]

    assert where("More Than 84,000 Without Power In MD After Thanksgiving Storm") == ["Maryland"]
    assert where("More Than 73,000 Without Power Across VA After Thanksgiving Storm") == ["Virginia"]
    assert where("NJ storm aftermath sees roads flooded, thousands without power Friday") == ["New Jersey"]
    assert where("More than 190,000 power outages across eastern Pa. from Thanksgiving storm") == ["Pennsylvania"]
    assert where("Outages in N.J. top 100,000") == ["New Jersey"]
    # Codes that are words or other things don't count.
    assert where("PA system fails at game") == []
    assert where("Hundreds without power in OK after storm") == []


def save(store, text, when, where=NOWHERE, category="Infrastructure"):
    message = Message("OSINT", text, received_at=when, fields={"type": "NEWS"})
    message_id = store.save_message(message, text + when.isoformat())
    report = store.assign_report(message_id, message, AnalysisResult(True, category, "medium", text, 0.9),
                                 state=where.state)
    return store.assign_event(report.report_id, category, set(), where, text, "", key_terms(text), "",
                              incident_marks(text))


def test_outages_group_with_outages_not_with_a_gas_leak_nearby(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "s2.db")
    reading = Place(40.34, -75.93, "city", "PA", 2)
    leak = save(store, "1 dead, 2 hospitalized after gas leak discovered in Reading home", T0, reading)
    berks = save(store, "Hundreds experience power outages in Berks, Bucks counties", T0 + timedelta(hours=2),
                 Place(40.41, -75.94, "county", "PA", 2))
    philly = save(store, "More than 26,000 PECO customers without power across Philadelphia region",
                  T0 + timedelta(hours=3), Place(40.00, -75.17, "city", "PA", 2))
    assert berks != leak and philly == berks
    assert store.event_by_id(leak).title.startswith("1 dead")
    assert store.event_by_id(berks).title == "Power outages — Pennsylvania · 26,000 without power"


def test_an_outage_event_is_named_after_where_most_reports_are(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "s2.db")
    wildwood = Place(38.58, -90.67, "city", "MO", 5)
    st_louis = Place(38.64, -90.24, "city", "MO", 5)
    first = save(store, "Power outage prompts boil water advisory for some Wildwood residents", T0, wildwood)
    for hours, text in ((1, "Winter storm leaves 125,000 St. Louis homes without power"),
                        (2, "Thanksgiving in the dark: thousands across St. Louis area left without power"),
                        (3, "St. Louis restaurant opens doors to families without power on Thanksgiving")):
        assert save(store, text, T0 + timedelta(hours=hours), st_louis) == first
    assert store.event_by_id(first).title == "Power outages — St. Louis, MO · 125,000 without power"
    assert store.connection.execute("SELECT lat, lon FROM events WHERE id = ?", (first,)).fetchone() == (38.64, -90.24)


def test_stories_naming_no_place_are_one_story_only_for_a_day(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "s2.db")
    first = save(store, "Some 600,000 without power on US East Coast after Thanksgiving storm", T0)
    assert save(store, "Thanksgiving storms leave nearly 700,000 without power", T0 + timedelta(hours=5)) == first
    # A story with a state is not the regional story; nor is a stray outage two days on.
    assert save(store, "62K remain without power after Maryland storm", T0 + timedelta(hours=6),
                Place(None, None, "state", "MD", 2)) != first
    assert save(store, "Hundreds without power after crash", T0 + timedelta(days=2)) != first
    assert store.event_by_id(first).title == "Power outages — no place named · 700,000 without power"


def test_a_storm_event_still_takes_stories_that_mention_outages(tmp_path) -> None:
    store = SQLiteStore(tmp_path / "s2.db")
    tulsa = Place(36.15, -95.99, "city", "OK", 6)
    first = save(store, "Tornado warning for Tulsa as storms move in", T0, tulsa, "Climate / Environment")
    assert save(store, "Tornado damages homes in Tulsa, thousands without power", T0 + timedelta(hours=1), tulsa,
                "Climate / Environment") == first


def test_outage_titles() -> None:
    assert outage_title([(None, None, "", "SOME 600 000 WITHOUT POWER")]) == ("Power outages · 600,000 without power",
                                                                             None)
    title, point = outage_title([(40.6, -74.4, "NJ", "A"), (40.0, -75.2, "PA", "B"), (40.1, -74.9, "PA", "C")])
    assert title == "Power outages — PA, NJ" and point is None


def test_a_js8call_record_reads_as_its_text(tmp_path) -> None:
    record = json.dumps({"CMD": " ", "FREQ": 7117346, "FROM": "WA0AW", "GRID": " EM48",
                         "TEXT": "WA0AW: @MAGNET ,EM48SM,3,A03,331111111111,MO-POWER OUTAGE BALLWIN MO SINCE 11P CST 11/25,"
                                 "{&%} ♢ ", "TO": "@MAGNET", "UTC": 1795737837027, "_ID": -1})
    assert report_text(record) == "MO POWER OUTAGE BALLWIN MO SINCE 11P CST 11 25"
    # A report saved before 0.65.0 with the record's leftovers as its text is repaired.
    path = tmp_path / "s2.db"
    store = SQLiteStore(path)
    message = Message("JS8Call", record, received_at=T0)
    message_id = store.save_message(message, "js8-1")
    report = store.assign_report(message_id, message, AnalysisResult(True, "Infrastructure", "medium", "x", 0.9))
    store.connection.execute("UPDATE reports SET report_text = 'U2662 TO UTC 1795737837027 ID 1' WHERE id = ?",
                             (report.report_id,))
    store.set_setting("repair.record_texts", "0")
    store.connection.commit()
    store.connection.close()
    store = SQLiteStore(path)
    assert store.connection.execute("SELECT report_text FROM reports WHERE id = ?", (report.report_id,)).fetchone()[0] \
        == "MO POWER OUTAGE BALLWIN MO SINCE 11P CST 11 25"


def test_outages_are_bolts_on_the_map_and_can_be_shown_alone(tmp_path, main_window) -> None:
    import time

    import pytest
    from PySide6.QtWidgets import QApplication

    from s2_watch.locating import ResolvedLocation

    app = QApplication.instance()
    window = main_window(tmp_path / "map.db")
    window.resize(1200, 900)
    window.tabs.setCurrentWidget(window.map_tab)
    window.show()
    view = window.map_view
    deadline = time.monotonic() + 30
    while not view._page_ready and time.monotonic() < deadline:
        app.processEvents()
    if not view._page_ready:
        pytest.skip("the map page didn't load")
    big = Message("OSINT", "Winter storm leaves 125,000 St. Louis homes without power", fields={"type": "NEWS"})
    back = Message("OSINT", "Power restored to nearly 2,000 people after outage in Tyler", fields={"type": "NEWS"})
    other = Message("OSINT", "Shooting in Tulsa", fields={"type": "NEWS"})
    for message, (lat, lon) in ((big, (38.64, -90.24)), (back, (32.35, -95.30)), (other, (36.15, -95.99))):
        view.add_message(message, [ResolvedLocation("city", lat, lon, "x")])
        view.set_message_category(message, "Crime" if message is other else "Infrastructure")

    def page(script):
        settle = time.monotonic() + 1.0
        while time.monotonic() < settle:
            app.processEvents()
        result = []
        view._web_view.page().runJavaScript(script, 0, result.append)
        deadline = time.monotonic() + 5
        while not result and time.monotonic() < deadline:
            app.processEvents()
        return json.loads(result[0])

    # Only this test's markers: the window may also be reading the station's own sources.
    ours = json.dumps([str(id(message)) for message in (big, back, other)])
    markers = f"JSON.stringify([...markersByKey.values()].filter(m => {ours}.includes(m.location.message_id))" \
              ".map(m => [m.location.outage, m.location.restored, m.options.icon.options.iconSize[0]]).sort())"
    assert page(markers) == [[False, False, 26], [True, False, 42], [True, True, 30]]
    window.map_outages_only.setChecked(True)
    assert [outage for outage, _restored, _size in page(markers)] == [True, True]
    assert window.store.get_setting("map.filter.outages_only") == "1"
