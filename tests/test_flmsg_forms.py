"""FLMSG SitReps, StatReps and other custom forms are read by their fields' labels, with the
newest version of each form, and the sender's own judgement drives the analysis."""

import json
from pathlib import Path

from s2_watch.adapters.flmsg_files import FLMSGFileAdapter
from s2_watch.analysis.rules import RuleBasedNewsAnalyzer
from s2_watch.flmsg_forms import decode, definitions, form_family, form_text, newest, parse_form
from s2_watch.form_reports import apply_form
from s2_watch.locating import LocationResolver
from s2_watch.models import Message

SITREP = ("CUSTOM_FORM,magnet_sitrep_V1.0.3.html\nL01,KG5RKW\nL02,KT5DC\nL03,Priority\nL04,New\n"
          "L05,Infrastructure\nL06,Human\nL07,T\nL08,MR06\nL09,Texas\nL10,United States of America\n"
          "L11,EM00TN\nL12,Local\nL13,POWER AND COMMUNICATIONS FAILURE\\nHorseshoe Bay without power.\n"
          "L14,261115-0018z\n")
STATREP = ("CUSTOM_FORM,amrron_statrep_V5.1.html\nL01a,QST\nL01b,N7TCF\nL03,241227-0250z\nL04,AZ\n"
           "L05,DM25ug\nL07,R\nL12,Y\nL18,Power out since noon.\n")


def flmsg_file(folder: Path, name: str, body: str) -> Path:
    path = folder / name
    path.write_text(f"<flmsg>4.0.24\n:hdr_fm:21 \nKT5DC 20261511002238\n<customform>\n:mg:{len(body)} {body}",
                    encoding="utf-8")
    return path


def test_only_the_newest_version_of_each_form_is_used(tmp_path) -> None:
    assert form_family("magnet_sitrep_V1.1.1.html") == ("magnet_sitrep", (1, 1, 1))
    assert form_family("AMCON_BLANKv4.html") == ("amcon_blank", (4,))
    old = parse_form('<p>1. To: <input name="L01"></p>', "magnet_sitrep_V1.0.3.html")
    new = parse_form('<p>1. Recipient: <input name="L01"></p>', "magnet_sitrep_V1.1.1.html")
    assert newest([new, old])["magnet_sitrep"] is new and newest([old, new])["magnet_sitrep"] is new
    carried = definitions(None)               # S2 Watch's own copy: one version per form
    assert carried["magnet_sitrep"].file == "magnet_sitrep_V1.1.1.html"
    assert carried["amrron_statrep"].file == "amrron_statrep_V5.1.html"
    (tmp_path / "magnet_sitrep_V1.2.0.html").write_text('<p>1. To: <input name="L01"></p>', encoding="utf-8")
    assert definitions(str(tmp_path))["magnet_sitrep"].file == "magnet_sitrep_V1.2.0.html"   # a newer one installed


def test_a_sitrep_is_read_by_its_labels_and_old_short_codes_are_understood() -> None:
    decoded = decode(SITREP, folder=None)          # sent with 1.0.3, read with the newest (1.1.1)
    assert decoded.kind == "SITREP" and decoded.definition.file == "magnet_sitrep_V1.1.1.html"
    labels = {label: value for _id, label, value in decoded.entries}
    assert labels["Message Precedence"] == "Priority" and labels["Category Impacted"] == "Infrastructure"
    assert labels["Source Trust / Confidence"] == "Trusted"          # "T"
    assert decoded.roles["from"] == "KT5DC" and decoded.roles["recipient"] == "KG5RKW"
    assert decoded.roles["report_grid"] == "EM00TN" and decoded.roles["state"] == "Texas"
    assert decoded.narrative == "POWER AND COMMUNICATIONS FAILURE\nHorseshoe Bay without power."
    assert form_text(SITREP).startswith("POWER AND")


def test_a_statrep_s_conditions_left_green_are_green() -> None:
    decoded = decode(STATREP, folder=None)
    conditions = dict(decoded.conditions)
    assert conditions["Commercial Power"] == "Red" and conditions["Internet"] == "Yellow"
    assert conditions["Public Water"] == "Green"        # left at its first choice, so not sent
    assert decoded.roles["from"] == "N7TCF" and decoded.narrative == "Power out since noon."


def test_an_older_version_numbered_differently_is_shown_by_field_number() -> None:
    # MAGNET StatRep 1.1.0 had no Event Type: its fields don't fit 1.1.1's lists.
    decoded = decode("CUSTOM_FORM,magnet_statrep_V1.1.0.html\nL01,260205-0123z\nL04,k4rjr\nL06,Base\n"
                     "L07,Green\nL10,Power and comms normal here\n", folder=None)
    assert decoded.definition is None
    assert [label for _id, label, _value in decoded.entries] == ["L01", "L04", "L06", "L07", "L10"]
    assert decoded.narrative == "Power and comms normal here"


def test_the_sender_s_judgement_drives_the_analysis_and_the_grid_places_it(tmp_path) -> None:
    flmsg_file(tmp_path, "KT5DC-SITREP.k2s", SITREP)
    [message] = FLMSGFileAdapter(tmp_path).read_messages()
    assert message.fields["report"] == "SITREP" and message.fields["precedence"] == "Priority"
    assert ["Category Impacted", "Infrastructure"] in json.loads(message.fields["form_fields"])
    result = apply_form(message, RuleBasedNewsAnalyzer().analyze(message))
    assert (result.newsworthy, result.category, result.urgency) == (True, "Infrastructure", "high")
    assert result.confidence == 0.8 and not result.summary.startswith("CUSTOM_FORM")
    [place] = [location for location in LocationResolver().resolve(message) if "SitRep" in location.label]
    assert place.level == "precise" and place.state == "TX" and place.label == "SitRep area, grid EM00tn"
    resolved = Message("FLMSG", SITREP.replace("L04,New", "L04,Resolved"), fields={**message.fields,
                                                                                  "incident_status": "Resolved"})
    assert apply_form(resolved, None).urgency == "low"
    assert "situation resolved" in form_text(resolved.raw_content)       # closes its event


def test_a_statrep_that_isnt_all_green_is_news_and_all_green_leaves_it_to_its_words() -> None:
    from s2_watch.analysis.base import AnalysisResult

    red = Message("FLMSG", STATREP, fields={"report": "STATREP", "conditions": json.dumps(
        [["Commercial Power", "Red"], ["Internet", "Yellow"]])})
    rules = RuleBasedNewsAnalyzer()
    assert apply_form(red, rules.analyze(red)).urgency == "high" and apply_form(red, None).newsworthy
    qst = AnalysisResult(True, "Crime", "high", "QST hijacked cargo ship", 0.8)    # K9DGY's QSTs come as StatReps
    green = Message("Commstat", "QST hijacked cargo ship", fields={"type": "STATREP", "conditions": json.dumps(
        [["Power", "Green"], ["Water", "Unknown"]])})
    assert apply_form(green, qst) == qst
    quiet = AnalysisResult(False, "routine", "low", "all quiet", 0.1)
    assert not apply_form(green, quiet).newsworthy


def test_commstat_statreps_bring_their_conditions(tmp_path) -> None:
    import sqlite3

    from s2_watch.adapters.commstat_sqlite import CommstatSQLiteAdapter
    from s2_watch.form_reports import conditions

    database = tmp_path / "traffic.db3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE statrep (id INTEGER PRIMARY KEY, datetime TEXT, from_callsign TEXT, target TEXT, "
                           "comments TEXT, grid TEXT, scope TEXT, sr_id TEXT, map TEXT, power TEXT, water TEXT, "
                           "med TEXT, telecom TEXT, travel TEXT, internet TEXT, fuel TEXT, food TEXT, crime TEXT, "
                           "civil TEXT, political TEXT)")
        connection.execute("INSERT INTO statrep VALUES (1, '2026-12-01 12:00:00', 'WA0AW', '@MAGNET', 'Power out', "
                           "'EM48SM', 'MY QTH', 'A03', '3', '3', '1', '1', '2', '1', '1', '1', '1', '1', '1', '4')")
    [message] = CommstatSQLiteAdapter(database).read_messages()
    found = {label: colour for label, _value, colour in conditions(message)}
    assert found["Power"] == "Red" and found["Comms"] == "Yellow" and found["Political"] == "Unknown"
    assert apply_form(message, None).urgency == "high"


def test_a_bulletin_on_a_sitrep_form_doesn_t_give_its_items_the_form_s_place() -> None:
    from s2_watch.digest import split_digest

    body = ("CUSTOM_FORM,magnet_sitrep_V1.1.1.html\nL02,KD0NBV\nL09,Iowa\nL11,EN31\nL13,This is the MAGNET R5&7 "
            "Weekly Bulletin for 9/28/26.\\nIA – A steel plant will be built in Iowa, creating 1,750 jobs.\\n"
            "IL – NORAD fighter jets intercepted 10 aircraft over Chicago on Sunday.\\n"
            "MN – St. Paul's police chief is suing the mayor over harassment claims.\n")
    message = Message("FLMSG", body, fields={"filename": "bulletin.k2s", "report": "SITREP", "state": "Iowa",
                                             "report_grid": "EN31", "from": "KD0NBV", "form_fields": "[]"})
    items = split_digest(message)
    assert items and all("state" not in item.fields and "report_grid" not in item.fields for item in items)
    assert all(item.fields["from"] == "KD0NBV" for item in items)
    assert apply_form(items[0], None) is None              # an item is judged by its own words
