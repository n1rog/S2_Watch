"""The Radio tab and the message window: radio traffic as an operator reads it."""

import json
from datetime import datetime, timedelta, timezone

from s2_watch.analysis.base import AnalysisResult
from s2_watch.models import Message
from s2_watch.ui.message_window import MessageWindow, qsl_text

NOW = datetime.now(timezone.utc)


def save(store, message, key, result=None):
    message_id = store.save_message(message, key)
    if result is not None:
        store.save_analysis(message_id, result)
        return message_id, store.assign_report(message_id, message, result).report_id
    return message_id, None


def qst(source, minutes):
    return Message(source, "QST hijacked cargo ship MV Marsa Virgo off Yemen", NOW - timedelta(minutes=minutes),
                   fields={"type": "MESSAGES", "sender": "K9DGY", "recipient": "@GHOSTNET", "message_id": "S47"})


def test_the_radio_tab_lists_each_report_once_with_its_sources_and_filters(main_window) -> None:
    window = main_window()
    store = window.store
    result = AnalysisResult(True, "Crime", "high", "QST hijacked cargo ship", 0.8)
    save(store, qst("Commstat", 30), "c1", result)
    save(store, qst("MagCommstat", 30), "m1", result)
    save(store, Message("MagCommstat", "ND cloudy 33 degrees", NOW - timedelta(minutes=20), fields={
        "type": "STATREP", "sender": "KF0ENS", "recipient": "@ARES",
        "conditions": json.dumps([["Power", "Red"], ["Water", "Green"]])}), "s1",
        AnalysisResult(True, "Infrastructure", "high", "ND cloudy", 0.7))
    save(store, Message("OSINT", "A news story", NOW - timedelta(minutes=10), fields={"type": "NEWS"}), "o1",
         AnalysisResult(True, "Crime", "low", "news", 0.5))
    view = window.radio_view
    assert view.tree.headerItem().text(1) == "From" and window.tabs.tabText(1).startswith("Radio")
    view.refresh()
    assert view.tree.topLevelItemCount() == 2                     # the QST once, the StatRep; no OSINT
    rows = {view.tree.topLevelItem(row).text(3): view.tree.topLevelItem(row) for row in range(2)}
    assert rows["QST"].text(6) == "Commstat, MagCommstat · 2 copies" and rows["QST"].text(1) == "K9DGY"
    assert rows["StatRep"].text(5) == "Power Red"
    view.chips["qst"].setChecked(True)
    assert view.tree.topLevelItemCount() == 1 and view.tree.topLevelItem(0).text(3) == "QST"
    view.chips["stations"].setChecked(True)
    assert view.tree.headerItem().text(0) == "Station" and view.tree.topLevelItem(0).text(0) == "KF0ENS"
    assert view.tree.topLevelItem(0).text(3) == "Power Red"
    view.chips["all"].setChecked(True)
    view.station.setText("KF0ENS")
    assert view.tree.topLevelItemCount() == 1


def test_the_message_window_shows_the_card_every_copy_the_source_and_the_station(main_window) -> None:
    window = main_window()
    store = window.store
    result = AnalysisResult(True, "Crime", "high", "QST hijacked cargo ship", 0.8)
    _id, report_id = save(store, qst("Commstat", 30), "c1", result)
    save(store, qst("MagCommstat", 29), "m1", result)
    message_window = MessageWindow(store, window.format_display_time, window, report_id=report_id)
    page = message_window.browser.toPlainText()
    assert "2 copies received (one report)" in page and "Commstat" in page and "MagCommstat" in page
    assert "From K9DGY" in page and "@GHOSTNET" in page
    station = message_window.station_html("K9DGY")
    assert "Station K9DGY" in station and "2 messages in 30 days" in station
    message_window.deleteLater()


def test_a_sitrep_shows_as_a_card_and_a_qsl_is_ready(main_window) -> None:
    window = main_window()
    sitrep = Message("FLMSG", "CUSTOM_FORM,magnet_sitrep_V1.1.1.html\nL01,KG5RKW\nL02,KT5DC\nL03,R\nL04,N\n"
                     "L05,I\nL07,TM\nL11,EM00TN\nL13,Power and comms failure at my QTH\n",
                     NOW - timedelta(hours=1), fields={"type": "K2S", "sender": "KT5DC",
                                                      "filename": "KT5DC-20261115-002234Z-10.k2s"})
    message_id, _report = save(window.store, sitrep, "f1")
    message_window = MessageWindow(window.store, window.format_display_time, window, message=sitrep,
                                   message_id=message_id, my_call="N1ROG")
    page = message_window.browser.toPlainText()
    assert "MAGNET Situation Report" in page and "Trusted / Medium" in page and "Infrastructure" in page
    assert "Power and comms failure at my QTH" in page
    assert message_window.qsl.startswith("QSL SITREP KT5DC-20261115-002234Z-10 RCVD") and message_window.qsl.endswith(
        "DE N1ROG")
    # Asked to confirm by Commstat: the file is found, and the same QSL is offered.
    ask = Message("MagCommstat", "SITREP KT5DC-20261115-002234Z SENT VIA FLMSG. PSE CONFIRM RECEIVED.", NOW,
                  fields={"type": "MESSAGES", "sender": "KT5DC", "recipient": "N1ROG"})
    asked = MessageWindow(window.store, window.format_display_time, window, message=ask, my_call="N1ROG")
    assert "You have it" in asked.browser.toPlainText() and asked.qsl.startswith("QSL SITREP KT5DC-20261115-002234Z")
    assert qsl_text("X", datetime(2026, 11, 15, 0, 24, tzinfo=timezone.utc), "N1ROG") == "QSL X RCVD 150024Z DE N1ROG"
    message_window.deleteLater()
    asked.deleteLater()


def test_live_monitor_shows_who_sent_it_to_whom_and_a_form_s_words(main_window) -> None:
    window = main_window()
    window.messages.setSortingEnabled(False)          # as handle_batch inserts them
    window.insert_live_row(qst("Commstat", 1))
    window.insert_live_row(Message("FLMSG", "CUSTOM_FORM,magnet_general_V1.1.1.html\nL03,W6ZYC\nL02,MR09\n"
                                   "L06,Public Safety Bulletin\nL07,West coast storms\n", NOW,
                                   fields={"type": "K2S", "sender": "W6ZYC"}))
    columns = window.LIVE_COLUMNS
    assert window.messages.item(0, columns.index("From")).text() == "K9DGY"
    assert window.messages.item(0, columns.index("To")).text() == "@GHOSTNET"
    assert window.messages.item(1, columns.index("Message")).text() == "Public Safety Bulletin West coast storms"
    assert window.messages.item(1, columns.index("To")).text() == "MR09"


def test_a_statrep_saved_before_conditions_gets_them_when_read_again(tmp_path) -> None:
    from s2_watch.storage import SQLiteStore

    store = SQLiteStore(tmp_path / "s2.db")
    before = Message("Commstat", "Power out", NOW, fields={"type": "STATREP", "sender": "WA0AW", "message_id": "A03"})
    message_id = store.save_message(before, "k1")
    again = Message("Commstat", "Power out", NOW, fields={**before.fields, "sender": "changed",
                                                          "conditions": json.dumps([["Power", "Red"]])})
    assert store.save_message(again, "k1") == message_id
    [(_id, saved)] = store.report_copies(0) or [(message_id, store._message_row(*store.connection.execute(
        "SELECT source_application, form_name, raw_content, received_at, fields_json FROM messages WHERE id = ?",
        (message_id,)).fetchone()))]
    assert saved.fields["conditions"] == '[["Power", "Red"]]' and saved.fields["sender"] == "WA0AW"


def test_a_statrep_s_marker_is_ringed_by_its_worst_condition(main_window) -> None:
    window = main_window()
    statrep = Message("Commstat", "Power out", NOW, fields={
        "type": "STATREP", "sender": "WA0AW", "grid": "EM48SM",
        "conditions": json.dumps([["Power", "Red"], ["Comms", "Yellow"], ["Water", "Green"]])})
    window.map_view.add_message(statrep)
    [marker] = [location for location in window.map_view._locations if location["kind"] == "station"
                and "WA0AW" in location["label"]]
    assert marker["status"] == "red" and marker["label"].endswith("StatRep: Power Red, Comms Yellow")


def test_the_radio_operator_layout_and_radio_only(main_window) -> None:
    window = main_window()
    names = [window.tabs.widget(index).objectName() for index in range(window.tabs.count())]
    window.radio_layout_action.setChecked(True)
    hidden = {names[index] for index in range(window.tabs.count()) if not window.tabs.isTabVisible(index)}
    # Messages is hidden while the S2 Watch network is off (0.67.0), whatever the layout.
    assert hidden == {"History", "Possible Misses", "Reports", "Metrics", "Messages"}
    assert window.store.get_setting("ui.radio_layout") == "1"
    window.radio_layout_action.setChecked(False)
    assert all(window.tabs.isTabVisible(index) for index in range(window.tabs.count())
               if names[index] != "Messages")
    news = Message("OSINT", "A news story about a fire", NOW, fields={"type": "NEWS"})
    radio = qst("Commstat", 1)
    window.analysis.setSortingEnabled(False)
    for message in (news, radio):
        window.insert_analysis_row(message, AnalysisResult(True, "Crime", "high", message.raw_content, 0.8))
    window.news_radio_only.setChecked(True)
    shown = [window.analysis.item(row, 1).text() for row in range(window.analysis.rowCount())
             if not window.analysis.isRowHidden(row)]
    assert shown == ["Commstat"]


def test_each_copy_says_whether_it_was_heard_on_air_or_came_from_a_server(main_window) -> None:
    window = main_window()
    store = window.store
    result = AnalysisResult(True, "Crime", "high", "QST hijacked cargo ship", 0.8)
    server = qst("Commstat", 30)
    server.fields.update({"path": "server"})
    heard = qst("MagCommstat", 29)
    heard.fields.update({"rig": "IC-705", "path": "air"})
    save(store, server, "c1", result)
    save(store, heard, "m1", result)
    only_server = Message("Commstat", "QST net tonight on 7.107", NOW - timedelta(minutes=5),
                          fields={"type": "MESSAGES", "sender": "K9DGY", "recipient": "@GHOSTNET", "path": "server"})
    save(store, only_server, "c2", AnalysisResult(True, "Politics", "low", "net", 0.6))
    view = window.radio_view
    view.refresh()
    vias = sorted(view.tree.topLevelItem(row).text(6) for row in range(view.tree.topLevelItemCount()))
    assert vias == ["Commstat (server)", "Commstat (server), MagCommstat (IC-705) · 2 copies"]
    view.on_air.setChecked(True)
    assert view.tree.topLevelItemCount() == 1 and "IC-705" in view.tree.topLevelItem(0).text(6)
    view.on_air.setChecked(False)
