"""How a message reached this station, as Commstat and MagCommstat record it (0.66.4)."""

import sqlite3
from pathlib import Path

from s2_watch.adapters.commstat_sqlite import CommstatSQLiteAdapter
from s2_watch.adapters.magcommstat_sqlite import MagCommstatSQLiteAdapter
from s2_watch.delivery import commstat_path, describe, label, magcommstat_path, on_air
from s2_watch.models import Message


def test_the_codes_each_application_keeps() -> None:
    assert [commstat_path(code) for code in (0, 1, 2, 3, None)] == ["", "air", "server", "server", ""]
    assert magcommstat_path("IC-705") == "air" and magcommstat_path("BACKBONE") == "backbone"
    assert magcommstat_path(None, global_id=4475, freq=7107000) == "backbone"    # a server copy keeps its frequency
    assert magcommstat_path("", 0, 7115000) == "air" and magcommstat_path("", 0, 0) == ""
    assert on_air(Message("JS8Call", "x")) and not on_air(Message("APRS", "x")) and label(Message("OSINT", "x")) == "OSINT"
    old = Message("MagCommstat", "x", fields={"rig": "IC-705"})          # saved before the path was kept
    assert label(old) == "MagCommstat (IC-705)" and describe(old) == "heard on the air by your station (IC-705)"


def test_the_adapters_read_how_each_message_came(tmp_path: Path) -> None:
    commstat = tmp_path / "commstat.db3"
    with sqlite3.connect(commstat) as connection:
        connection.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, datetime TEXT, from_callsign TEXT, "
                           "target TEXT, message TEXT, msg_id TEXT, source INTEGER)")
        connection.execute("CREATE TABLE alerts (id INTEGER PRIMARY KEY, datetime TEXT, from_callsign TEXT, target TEXT, "
                           "title TEXT, message TEXT, color INTEGER, alert_id TEXT)")
        connection.execute("CREATE TABLE statrep (id INTEGER PRIMARY KEY, datetime TEXT, from_callsign TEXT, target TEXT, "
                           "comments TEXT, grid TEXT, scope TEXT, sr_id TEXT)")
        connection.executemany("INSERT INTO messages VALUES (?, '2026-12-05 10:00:00', 'K9DGY', '@GHOSTNET', ?, ?, ?)",
                               [(1, "QST one", "A1", 1), (2, "QST two", "A2", 3)])
    read = CommstatSQLiteAdapter(commstat).read_messages()
    assert [label(message) for message in read] == ["Commstat (on air)", "Commstat (server)"]
    assert "never transmitted" in describe(read[1])

    magcommstat = tmp_path / "mag.db3"
    with sqlite3.connect(magcommstat) as connection:
        connection.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, utc TEXT, from_call TEXT, to_call TEXT, "
                           "body TEXT, group_name TEXT, rig_name TEXT, msg_id TEXT, global_id INTEGER, freq REAL)")
        connection.execute("CREATE TABLE alerts (id INTEGER PRIMARY KEY, utc TEXT, from_call TEXT, to_call TEXT, "
                           "title TEXT, message TEXT, color INTEGER, alert_id TEXT)")
        connection.execute("CREATE TABLE statrep (id INTEGER PRIMARY KEY, utc TEXT, from_call TEXT, to_call TEXT, "
                           "remarks TEXT, grid TEXT, scope TEXT, msg_id TEXT, rig_name TEXT, global_id INTEGER, freq REAL)")
        connection.execute("INSERT INTO messages VALUES (1, '2026-12-05 10:00:00', 'K9DGY', '@GHOSTNET', 'QST', '', "
                           "'BACKBONE', 'B1', 4475, 7107000)")
        connection.execute("INSERT INTO statrep VALUES (1, '2026-12-05 10:00:00', 'KF0ENS', '@ARES', 'ok', 'EN16', "
                           "'My Location', 'S1', NULL, 0, 7115000)")
    read = MagCommstatSQLiteAdapter(magcommstat).read_messages()
    assert [label(message) for message in read] == ["MagCommstat (backbone)", "MagCommstat (on air)"]
