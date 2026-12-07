"""Worldwide coverage: places abroad, world areas, and sources following the coverage."""

import json

import pytest

from s2_watch import world
from s2_watch.adapters import osint, osint_more
from s2_watch.adapters.aprs_is import parse_bulletin
from s2_watch.locating import LocationResolver
from s2_watch.models import Message

from tests.test_sources import NOW, serve


@pytest.fixture
def coverage():
    """Set the coverage for a test; back to the U.S. alone afterwards."""
    yield world.set_coverage
    world.set_coverage({"us"})


@pytest.mark.parametrize("text, place", [
    ("QST YEMEN SAUDI-LED COALITION AIRSTRIKES", ("country", "Yemen")),
    ("Drone attack on Kyiv overnight", ("city", "Kiev")),
    ("RIOTS IN LONDON", ("city", "London")),
    ("STRIKES IN LEBANON", ("country", "Lebanon")),
    ("STRIKES IN ATHENS, GREECE", ("city", "Athens")),
])
def test_places_abroad_are_found(text, place) -> None:
    assert world.load_world().find(text)[:2] == place


@pytest.mark.parametrize("text", [
    "LEBANON PA FLOODING",            # a U.S. town with its state
    "MOSCOW ID STORM",
    "PARIS TX TORNADO",
    "CHAD SAID THE NET IS OPEN",      # a name, not the country
    "TURKEY DINNER AT NET",
    "ATHENS POWER OUT",               # Athens, GA is big enough to be the likelier one
])
def test_us_places_and_ordinary_words_are_not_placed_abroad(text) -> None:
    assert world.load_world().find(text) is None


def test_us_places_come_first_and_points_get_their_area() -> None:
    resolver = LocationResolver()
    [tulsa] = resolver.resolve(Message("JS8Call", "W5ABC: FLOODING IN TULSA, OK"))
    assert tulsa.state == "OK" and world.location_area(tulsa) == "us"
    [paris] = resolver.resolve(Message("OSINT", "Protests in Paris, France turn violent"))
    assert paris.label == "Paris, France" and world.location_area(paris) == "europe"
    w = world.load_world()
    assert w.area_of(25.1, -80.2) == "us"                 # at sea off Miami: the nearest coast is American
    assert w.area_of(19.4, -99.1) == "north_america"      # Mexico City
    assert w.area_of(14.6, -90.5) == "central_america"    # Guatemala City
    assert w.area_of(18.2, -66.5) == "us"                 # Puerto Rico
    assert w.area_of(0.0, -30.0) is None                  # mid-Atlantic


def test_gdelt_asks_for_us_news_only_while_the_us_alone_is_covered(coverage) -> None:
    assert "sourcecountry%3AUS" in osint.gdelt_url()
    coverage({"us", "europe"})
    assert "sourcecountry" not in osint.gdelt_url()
    assert osint.covered_text("Riots in Paris, France") and not osint.covered_text("Riots in Lagos, Nigeria")


def test_quakes_follow_the_coverage_and_m6_counts_anywhere(monkeypatch, coverage) -> None:
    def quake(mag, lat, lon):
        return {"id": f"q{mag}{lat}", "properties": {"mag": mag, "time": int(NOW.timestamp() * 1000), "place": "x", "url": ""},
                "geometry": {"coordinates": [lon, lat, 10]}}
    feed = {"features": [quake(5.0, 35.7, 139.7), quake(6.4, -33.4, -70.6), quake(4.2, 36.1, -96.0)]}
    monkeypatch.setattr(osint, "_get", lambda url: json.dumps(feed).encode())
    us_only = osint.fetch_usgs_earthquakes()
    assert [m.fields["magnitude"] for m in us_only] == ["6.4", "4.2"]         # Japan M5.0 isn't covered
    coverage({"us", "asia"})
    assert [m.fields["magnitude"] for m in osint.fetch_usgs_earthquakes()] == ["5.0", "6.4", "4.2"]


def test_gdacs_and_country_outages_keep_covered_areas(monkeypatch, coverage) -> None:
    serve(monkeypatch, {"features": [
        {"properties": {"eventtype": "TC", "eventid": 1, "episodeid": 1, "name": "Cyclone A", "alertlevel": "Red",
                        "country": "Japan", "todate": NOW.isoformat()}, "geometry": {"coordinates": [139.7, 35.7]}},
        {"properties": {"eventtype": "FL", "eventid": 2, "episodeid": 1, "name": "Flood B", "alertlevel": "Orange",
                        "country": "Spain", "todate": NOW.isoformat()}, "geometry": {"coordinates": [-0.4, 39.5]}}]})
    coverage({"us", "europe"})
    assert [m.raw_content.split(":")[1].split("—")[0].strip() for m in osint_more.fetch_world_disasters()] == ["Flood B"]
    serve(monkeypatch, {"data": [
        {"entity": {"code": "UA", "name": "Ukraine"}, "time": int(NOW.timestamp()), "level": "critical",
         "value": 1, "historyValue": 10, "datasource": "bgp"},
        {"entity": {"code": "NG", "name": "Nigeria"}, "time": int(NOW.timestamp()), "level": "critical",
         "value": 1, "historyValue": 10, "datasource": "bgp"}]})
    coverage({"europe"})                                   # no U.S.: countries only
    assert [m.fields["state"] for m in osint_more.fetch_internet_outages()] == ["Ukraine"]


def test_us_sources_pause_without_the_us_and_aprs_opens_up(coverage) -> None:
    assert {"spc", "nifc", "fema"} <= osint.US_ONLY and "usgs" not in osint.US_ONLY
    line = "DL1ABC>APRS,TCPIP*::BLN1     :Hochwasser in Dresden"
    assert parse_bulletin(line, NOW, us_only=True) is None
    assert parse_bulletin(line, NOW, us_only=False).fields["sender"] == "DL1ABC"


def test_the_coverage_menu_sets_and_saves_the_coverage(tmp_path, main_window, coverage) -> None:
    window = main_window()
    window.set_coverage_areas({"us", "europe"})
    assert world.COVERAGE == {"us", "europe"} and window.store.get_setting("coverage.areas") == "us,europe"
    assert "gdacs" in window.enabled_osint_sources()          # worldwide disasters switched on with it
    window.set_coverage_areas(set())                           # nothing ticked: back to the U.S.
    assert world.COVERAGE == {"us"}


def test_the_coverage_dialog_takes_several_areas_and_cancel_changes_nothing(main_window, coverage) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialogButtonBox

    from s2_watch.ui.coverage_dialog import CoverageDialog

    window = main_window()

    def answer(ok, ticks):
        def press():
            dialog = next(w for w in QApplication.topLevelWidgets() if isinstance(w, CoverageDialog) and w.isVisible())
            for key in ticks:
                dialog.boxes[key].setChecked(True)            # the dialog stays open between ticks
            assert dialog.isVisible()
            button = QDialogButtonBox.StandardButton.Ok if ok else QDialogButtonBox.StandardButton.Cancel
            dialog.buttons.button(button).click()
        QTimer.singleShot(0, press)

    answer(False, ("europe", "africa"))
    window.choose_coverage()
    assert world.COVERAGE == {"us"}
    answer(True, ("europe", "africa", "asia"))
    window.choose_coverage()
    assert world.COVERAGE == {"us", "europe", "africa", "asia"}
    assert window.store.get_setting("coverage.areas") == "us,europe,africa,asia"
    dialog = CoverageDialog(None, {"us"})
    dialog.boxes["us"].setChecked(False)
    assert not dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled()   # nothing covered: no OK


def test_what_is_on_screen_hides_with_an_area_taken_out_of_the_coverage(main_window, coverage) -> None:
    from datetime import datetime, timezone

    from s2_watch.analysis.base import AnalysisResult
    from s2_watch.events import EventSummary

    resolver = LocationResolver()
    paris_message = Message("OSINT", "Protests in Paris, France turn violent")
    tulsa_message = Message("JS8Call", "W5ABC: FLOODING IN TULSA, OK")
    paris, tulsa = resolver.resolve(paris_message), resolver.resolve(tulsa_message)
    now = datetime.now(timezone.utc)

    def event(state, region, point):
        return EventSummary(1, "x", "Civil Unrest", state, region, now, now, 1, ("OSINT",), "high", "", None,
                            points=[point])
    coverage({"us", "europe"})
    assert world.locations_covered(paris) and world.event_covered(event("France", None, (48.86, 2.35)))
    window = main_window()
    window.rescan_sources = lambda: None          # what's already on screen, not a fresh re-read
    window.set_coverage_areas({"us", "europe"})
    result = AnalysisResult(True, "Civil Unrest", "high", "Protests", 0.8)
    window.map_view.add_message(paris_message, paris)
    window.map_view.add_message(tulsa_message, tulsa)
    window.insert_analysis_row(paris_message, result, None, paris)
    window.insert_analysis_row(tulsa_message, result, None, tulsa)
    window.apply_news_rows_limit()
    assert not any(window.analysis.isRowHidden(row) for row in range(2))
    window.set_coverage_areas({"us"})                          # Europe out: Paris hides, Tulsa stays
    shown = [window.analysis.item(row, 0).data(window.LOCATIONS_ROLE)[0].label
             for row in range(window.analysis.rowCount()) if not window.analysis.isRowHidden(row)]
    assert shown == [tulsa[0].label]
    assert {marker["label"] for marker in window.map_view._visible_locations()} == {tulsa[0].label}
    assert not world.event_covered(event("France", None, (48.86, 2.35)))
    assert world.event_covered(event("OK", 6, (36.15, -95.99))) and world.locations_covered([])  # no place: shown
    advisory = Message("OSINT", "State Dept travel advisory: France - Level 2", fields={"type": "TRAVEL ADVISORY"})
    assert world.message_covered(advisory, paris) and not world.message_covered(paris_message, paris)


@pytest.mark.parametrize("text, sender, label", [
    ("Police fire tear gas as new French protests kick off | The Peninsula Qatar", "thepeninsulaqatar.com", "France"),
    ("Israel orders lockdown of West Bank – NBC Los Angeles", "nbclosangeles.com", "Israel"),  # not the outlet's city
    ("Oak Brook police use plate readers – NBC Chicago", "nbcchicago.com", "Oak Brook, IL"),  # the town, not the outlet
    ("Police use plate readers – NBC Chicago", "nbcchicago.com", "Chicago, IL"),  # no other place: the outlet's
    ("Fire in Tulsa - Oklahoma", "example.com", "Tulsa, OK"),                  # a dash that isn't the outlet
    ("Storm floods French Quarter in New Orleans | WWL", "wwltv.com", "New Orleans, LA"),
    ("Chinese restaurant fire downtown", "example.com", None),                 # a nationality alone isn't a place
])
def test_headline_outlets_are_not_places_and_nationalities_place_national_news(text, sender, label) -> None:
    found = LocationResolver().resolve(Message("OSINT", text, fields={"type": "NEWS", "sender": sender}))
    assert (found[0].label if found else None) == label


def test_aprs_bulletins_carry_their_stations_position(monkeypatch) -> None:
    from datetime import timedelta

    from s2_watch.adapters import aprs_is

    assert aprs_is.parse_position("W5ABC-10>APRS,TCPIP*:!3609.24N/09559.57W#PHG2360") == ("W5ABC-10", 36.154, -95.9928)
    assert aprs_is.parse_position("W5ABC-10>APRS,TCPIP*:@092345z3609.24N/09559.57W_wx")[1:] == (36.154, -95.9928)
    assert aprs_is.parse_position("W5ABC-10>APRS:=/5L!!<*e7>7P[")[1:] == (49.5, -72.75)       # compressed (spec example)
    assert aprs_is.parse_position("W5ABC-10>APRS,TCPIP*::BLN1     :Net tonight") is None
    adapter = aprs_is.AprsIsAdapter(login="")                  # no connection: lines are fed by hand
    sent = []
    adapter._socket = type("Socket", (), {"sendall": lambda self, data: sent.append(data.decode())})()
    adapter._received("W5ABC-10>APRS,TCPIP*::BLN1     :Net tonight 1900")
    assert adapter.read_messages() == []                       # waiting for the station's beacon
    assert sent == ["#filter g/BLN* b/W5ABC-10\r\n"]           # ...which the filter now asks for
    adapter._received("W5ABC-10>APRS,TCPIP*:!3609.24N/09559.57W#")
    [bulletin] = adapter.read_messages()
    assert bulletin.raw_content.endswith("[W5ABC-10 position: lat 36.1540, lon -95.9928]")
    assert (bulletin.fields["lat"], bulletin.fields["lon"]) == ("36.1540", "-95.9928")
    [place] = LocationResolver().resolve(bulletin)
    assert place.label == "Station W5ABC-10" and place.state == "OK"   # no place named: where the station is
    adapter._received("W5ABC-10>APRS,TCPIP*::BLN2     :Flooding in Joplin, MO")
    [named] = adapter.read_messages()                          # position known: straight through
    assert "position: lat 36.1540" in named.raw_content and LocationResolver().resolve(named)[0].label == "Joplin, MO"
    adapter._received("K1XYZ>APRS,TCPIP*::BLN3     :Silent station")
    adapter._waiting = [(when - timedelta(minutes=11), message) for when, message in adapter._waiting]
    [silent] = adapter.read_messages()                         # no beacon within 10 minutes: without one
    assert "position" not in silent.raw_content and "lat" not in silent.fields


def test_aprs_keeps_only_stations_inside_the_coverage(coverage) -> None:
    from datetime import timedelta

    from s2_watch.adapters import aprs_is
    from s2_watch.missed_news import in_coverage

    coverage({"us", "north_america"})                          # not the whole world
    adapter = aprs_is.AprsIsAdapter(login="")
    adapter._socket = type("Socket", (), {"sendall": lambda self, data: None})()
    adapter._received("DO4DR-10>APRS,TCPIP*::BLN1WXERZ:DWD WARNUNG vor FROST in ERZ bis 07.11. 09:00")
    adapter._received("DO4DR-10>APRS,TCPIP*:!5049.55N/01232.87E#")       # its beacon: Germany
    adapter._received("DB0RVB>APRS,TCPIP*::BLN1WXGOE:DWD WARNUNG vor FROST - KREIS GOETTINGEN")   # never beacons
    adapter._received("VE3XYZ>APRS,TCPIP*::BLN1     :Ice storm in Ottawa")
    adapter._received("VE3XYZ>APRS,TCPIP*:!4525.20N/07541.80W#")         # Canada: North America
    adapter._received("W5ABC>APRS,TCPIP*::BLN2     :Net tonight 1900")    # U.S. call, no beacon
    adapter._waiting = [(when - timedelta(minutes=11), message) for when, message in adapter._waiting]
    assert sorted(m.fields["station"] for m in adapter.read_messages()) == ["VE3XYZ", "W5ABC"]
    # Already saved or listed: hidden the same way (a German station's warning names no place it knows).
    german = Message("APRS", "DB0RVB: BLN1WXGOE: DWD WARNUNG vor FROST - KREIS GOETTINGEN",
                     fields={"type": "BULLETIN", "sender": "DB0RVB", "station": "DB0RVB"})
    resolver = LocationResolver()
    assert not world.message_covered(german, resolver.resolve(german)) and not in_coverage(german, resolver)
    coverage({key for key, _label in world.AREAS})            # the whole world: everything
    assert world.message_covered(german, resolver.resolve(german)) and in_coverage(german, resolver)


@pytest.mark.parametrize("text, label", [
    ("HAIL REPORTED NEAR THE ARMORY", None),           # Ha'il, Saudi Arabia
    ("NICE WEATHER FOR A WALK TODAY", None),           # Nice, France
    ("MALE SUSPECT ARMED, HEADING EAST", None),        # Male, Maldives
    ("VAN OVERTURNED ON I-35", None),                  # Van, Turkey
    ("STORM DAMAGE IN NICE, FRANCE", "Nice, France"),  # with its country: the city
    ("QST MUSCAT OMAN PORT CLOSED", "Muscat, Oman"),
])
def test_city_names_that_are_everyday_words_need_their_country(text, label) -> None:
    found = LocationResolver().resolve(Message("JS8Call", text))
    assert (found[0].label if found else None) == label


def test_the_operators_net_follows_the_coverage_too(coverage) -> None:
    """From 0.66.6 the net's own traffic about a country not covered hides like news (shown
    everywhere in 0.65.2–0.66.5: a hijacked ship off Yemen, K9DGY's QST); ticking the area shows it."""
    from datetime import datetime, timezone

    from s2_watch.events import EventSummary

    coverage({"us"})
    qst = Message("MagCommstat", "QST MARITIME SECURITY LK42: SIX ARMED MEN HIJACKED A CARGO SHIP OFF YEMEN",
                  fields={"type": "STATREP", "grid": "LK42"})
    news = Message("OSINT", "Armed men hijack cargo ship off Yemen")
    spot = Message("JS8SuperSpotter", "DL1ABC: HOCHWASSER IN DRESDEN, GERMANY")
    resolver = LocationResolver()
    assert not world.message_covered(qst, resolver.resolve(qst))
    assert not world.message_covered(news, resolver.resolve(news))
    assert not world.message_covered(spot, resolver.resolve(spot))      # the whole world's stations
    now = datetime.now(timezone.utc)

    def event(sources):
        return EventSummary(1, "x", "Crime", "", None, now, now, 1, sources, "medium", "", None, points=[(12.5, 49.0)])
    assert not world.event_covered(event(("MagCommstat",))) and not world.event_covered(event(("OSINT",)))
    coverage({"us", "africa"})
    assert world.message_covered(qst, resolver.resolve(qst)) and world.event_covered(event(("MagCommstat",)))
