"""One aircraft's loss told twice is one event; a headline in braces keeps its words; reports
with no words never gather each other (0.66.3)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from s2_watch.analysis.base import AnalysisResult
from s2_watch.corroboration import hazards
from s2_watch.dedup import report_text
from s2_watch.events import incident_marks, key_terms, place_from_locations, report_hazards
from s2_watch.locating import LocationResolver
from s2_watch.models import Message
from s2_watch.storage import SQLiteStore

T0 = datetime(2026, 12, 5, 0, 36, tzinfo=timezone.utc)
RFI = ("RFI 4454 - Pilot rescued after F-16 fighter jet goes down near Strait of Hormuz||||\\\\An American F-16 "
       "fighter jet went down near the Strait of Hormuz on Friday, two U.S. officials told CBS News. The pilot was "
       "rescued by an unmanned boat. ||||The jet is believed to have been shot down by a surface-to-air missile, one "
       "official said.||||The F-16 \"Fighting Falcon\" has been widely used by the U.S. armed forces since the Cold "
       "War.||||A handful of U.S. military pilots have been shot down during the U.S.-Iran war. Most notably, Iran "
       "shot down an F-15E in early April.//")
BREAKING = ("{BREAKING | U.S. F-16 SHOT DOWN NEAR IRAN! | Russia Helps Iran Build ICBMs to Reach U.S.}"
            "{https://www.youtube.com/watch?v=tZzedDMa5hE}{&&}")
FIELDS = {"type": "MESSAGES", "sender": "AG4KN", "recipient": "@COMMSTAT"}


def test_a_headline_in_braces_keeps_its_words_and_figures_of_speech_are_no_hazard() -> None:
    assert report_text(BREAKING).startswith("BREAKING U S F 16 SHOT DOWN NEAR IRAN")
    assert report_text("W8UFO: @MAGNET POWER OUT IN TULSA {&%}") == "POWER OUT IN TULSA"
    assert {"F-16", "IRAN", "DOWN"} <= key_terms(BREAKING) and "BREAKING" not in key_terms(BREAKING)
    assert report_hazards(RFI) == set() and hazards("police opened fire") == set()
    assert hazards("a cold front brings snow") == {"winter"}
    assert "shooting" not in incident_marks(BREAKING) and not any(m.startswith("count:") for m in incident_marks(RFI))


def save(store, raw, when, summary, fields=FIELDS):
    message = Message("MagCommstat", raw, when, fields=fields)
    message_id = store.save_message(message, f"k{when.timestamp()}{len(raw)}")
    result = AnalysisResult(True, "Military Conflict", "high", summary, 0.8)
    store.save_analysis(message_id, result)
    report = store.assign_report(message_id, message, result)
    locations = LocationResolver().resolve(Message("MagCommstat", f"{raw} {summary}"))
    text = f"{raw} {summary}"
    return report.report_id, store.assign_event(
        report.report_id, "Military Conflict", report_hazards(text), place_from_locations(locations), summary, "",
        key_terms(text), "", incident_marks(text))


def test_two_reports_of_one_f16_are_one_event_and_blank_statreps_stay_apart(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "s2.db")
    first_report, first = save(store, RFI, T0, "F-16 fighter jet shot down near Strait of Hormuz")
    second_report, second = save(store, BREAKING, T0 + timedelta(minutes=7), "U.S. F-16 shot down near Iran")
    assert first_report != second_report and first == second
    blank = []
    for number in (3, 7):
        message = Message("MagCommstat", "", T0 + timedelta(hours=13, minutes=number),
                          fields={"type": "STATREP", "sender": "W5TWM", "message_id": f"P0{number}"})
        message_id = store.save_message(message, f"s{number}")
        blank.append(store.assign_report(message_id, message, None).report_id)
    assert len({second_report, *blank}) == 3        # neither StatRep joins the headline, nor each other
    store.close()
