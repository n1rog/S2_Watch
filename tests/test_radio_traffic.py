"""The Radio tab's rows: one per report however many copies came, who sent it to whom, its
kind and details, a digest's items under it, filters and the stations' latest StatReps."""

import json
from datetime import datetime, timedelta, timezone

from s2_watch.models import Message
from s2_watch.radio_traffic import (default_nets, details_of, garbled, group, matches, station_board)

T0 = datetime(2026, 11, 30, 4, 0, tzinfo=timezone.utc)


def row(message_id, message, report_id=None, **extra):
    return {"message_id": message_id, "message": message, "report_id": report_id, "event_id": None,
            "newsworthy": True, "category": "Crime", "urgency": "medium", "exercise": "", "state": "", **extra}


def qst(source, minutes=0):
    return Message(source, "QST hijacked cargo ship MV Marsa Virgo off Yemen", T0 + timedelta(minutes=minutes),
                   fields={"type": "MESSAGES", "sender": "K9DGY", "recipient": "@GHOSTNET", "message_id": "S47"})


def test_copies_of_one_report_are_one_row_with_every_source() -> None:
    [item] = group([row(1, qst("Commstat"), report_id=7), row(2, qst("MagCommstat", 1), report_id=7)])
    assert item.sources == ("Commstat", "MagCommstat") and len(item.copies) == 2
    assert (item.kind, item.sender, item.recipient) == ("QST", "K9DGY", "@GHOSTNET")
    assert item.when == T0


def test_a_sitrep_shows_its_own_judgement_and_a_statrep_its_conditions() -> None:
    sitrep = Message("FLMSG", "CUSTOM_FORM,magnet_sitrep_V1.1.1.html\nL01,KG5RKW\nL02,KT5DC\nL03,Priority\n"
                     "L04,New\nL05,Infrastructure\nL07,Trusted / Medium\nL13,Power and comms failure\n", T0,
                     fields={"type": "K2S", "sender": "KT5DC", "filename": "KT5DC.k2s"})
    statrep = Message("Commstat", "Power out", T0, fields={"type": "STATREP", "sender": "WA0AW", "recipient": "@MAGNET",
                                                           "conditions": json.dumps([["Power", "Red"], ["Water", "Green"]])})
    items = {item.kind: item for item in group([row(1, sitrep, 1), row(2, statrep, 2)])}
    assert details_of(items["SITREP"]) == "Priority · New · Infrastructure · Trusted / Medium"
    assert items["SITREP"].recipient == "KG5RKW" and items["SITREP"].text == "Power and comms failure"
    assert details_of(items["STATREP"]) == "Power Red"


def test_a_digest_lists_every_item_and_says_which_were_garbled_in_reception() -> None:
    body = ("BEG FLMSG DE MAGNET S2\nDTG 261129-1800Z / UNCLAS OSINT / PERIOD 22-29 NOV 26\nPRIORITY ITEMS:\n"
            "1. FEDERAL INTRUSIONS: CIA/ODNI/NGA UNCLAS OSINT SYSTEM BREACHED.\n"
            "2. BOOBA RANSOMWARE HIT EAST COAST WATER PLANT.\n"
            "3. FUEL: DIESEL 5.695 \x0fta �oNem SOUND. HORMUZ PAUSED.\nEND FLMSG\n")
    fields = {"type": "B2S", "sender": "KG5RKW", "filename": "SNAPSHOT.b2s"}
    parent = Message("FLMSG", body, T0, form_name="Digest", fields={**fields, "digest_parent": "1"})
    kept = Message("FLMSG", "BOOBA RANSOMWARE HIT EAST COAST WATER PLANT.", T0, fields={
        **fields, "message_id": "SNAPSHOT.b2s#2", "digest": "DTG 261129-1800Z", "digest_item": "2 of 3"})
    [digest] = group([row(1, parent), row(2, kept, report_id=5)])
    assert digest.kind == "DIGEST" and [child.text[:9] for child in digest.children] == [
        "FEDERAL I", "BOOBA RAN", "FUEL: DIE"]
    assert digest.children[1].report_id == 5 and digest.children[0].report_id is None
    assert details_of(digest) == ("3 items · 1 kept as reports · "
                                  "⚠ item 3 garbled in reception: ask for a repeat")
    assert details_of(digest.children[0]) == "not kept: no watch form matched"
    assert garbled("DIESEL 5.695 \x0fta") and not garbled("Plain words, 5 lines\nand a dash – too")


def test_filters_my_traffic_qsts_reports_and_a_station() -> None:
    mine = Message("MagCommstat", "WF CHECKIN", T0, fields={"type": "MESSAGES", "sender": "N1ROG",
                                                             "recipient": "@MAGNET"})
    to_me = Message("Commstat", "Excellent sir. TY. Rich", T0, fields={"type": "MESSAGES", "sender": "KD9DSS",
                                                                       "recipient": "N1ROG"})
    statrep = Message("MagCommstat", "ND cloudy", T0, fields={"type": "STATREP", "sender": "KF0ENS",
                                                               "recipient": "@ARES"})
    items = group([row(1, qst("Commstat"), 1), row(2, mine, 2), row(3, to_me, 3), row(4, statrep, 4)])
    nets = default_nets(items, "N1ROG")
    assert nets == ["@MAGNET"]
    assert {item.sender for item in items if matches(item, "mine", "N1ROG", nets)} == {"N1ROG", "KD9DSS"}
    assert {item.kind for item in items if matches(item, "qst")} == {"QST"}
    assert {item.sender for item in items if matches(item, "reports")} == {"KF0ENS"}
    assert {item.sender for item in items if matches(item, "all", station="K9DGY")} == {"K9DGY"}
    assert [item.sender for item in station_board(items)] == ["KF0ENS"]
