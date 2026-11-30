"""A source database that stopped changing because its application moved to a new folder
(Commstat 5 in ~/MyApps/Commstat-5, while S2 Watch read ~/MyApps/Commstat for three weeks)."""

import os
from datetime import datetime, timedelta, timezone

from s2_watch.review import review_items
from s2_watch.source_check import moved_sources, newer_copy

NOW = datetime(2026, 11, 30, 4, 0, tzinfo=timezone.utc)


def database(path, changed):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    os.utime(path, (changed.timestamp(), changed.timestamp()))
    return path


def test_a_newer_copy_in_a_sibling_folder_is_found(tmp_path) -> None:
    old = database(tmp_path / "Commstat" / "traffic.db3", NOW - timedelta(days=23))
    new = database(tmp_path / "Commstat-5" / "traffic.db3", NOW - timedelta(minutes=5))
    database(tmp_path / "MagCommstat" / "traffic.db3", NOW - timedelta(minutes=1))      # another application
    database(tmp_path / "Commstat-4" / "traffic.db3", NOW - timedelta(days=30))         # older still
    assert newer_copy(old, NOW)[0] == new
    # Gone altogether: the newer copy is found too.
    assert newer_copy(tmp_path / "Commstat" / "gone" / "traffic.db3", NOW) is None
    old.unlink()
    assert newer_copy(old, NOW)[0] == new


def test_a_database_in_use_or_without_a_newer_copy_is_left_alone(tmp_path) -> None:
    busy = database(tmp_path / "VarAC" / "VarAC.db", NOW - timedelta(hours=2))
    database(tmp_path / "VarAC2" / "VarAC.db", NOW - timedelta(minutes=1))
    quiet = database(tmp_path / "Quiet" / "traffic.db3", NOW - timedelta(days=9))
    database(tmp_path / "Quieter" / "other.db3", NOW)                                  # not the same file
    assert newer_copy(busy, NOW) is None and newer_copy(quiet, NOW) is None
    assert moved_sources({"VarAC": str(busy), "Commstat": str(quiet), "JS8SuperSpotter": ""}, NOW) == []


def test_a_moved_source_is_listed_in_needs_review(tmp_path) -> None:
    old = database(tmp_path / "Commstat" / "traffic.db3", NOW - timedelta(days=23))
    new = database(tmp_path / "Commstat-5" / "traffic.db3", NOW - timedelta(minutes=5))
    moved = moved_sources({"Commstat": str(old)}, NOW)
    items = review_items(NOW, [], set(), moved=moved)
    assert [(item.kind, item.title) for item in items] == [
        ("source", "Commstat isn't being read: its database is unchanged since 07 Nov")]
    assert str(new) in items[0].detail and items[0].target.newer == str(new)
    assert review_items(NOW, [], {items[0].key}, moved=moved) == []                      # hidden


def test_use_newer_database_switches_the_source(tmp_path, main_window) -> None:
    now = datetime.now(timezone.utc)
    old = database(tmp_path / "Commstat" / "traffic.db3", now - timedelta(days=23))
    new = database(tmp_path / "Commstat-5" / "traffic.db3", now - timedelta(minutes=5))
    window = main_window(tmp_path / "s2.db")
    for field in window.source_paths().values():
        field.setText("")
    window.commstat_path.setText(str(old))
    window._moved_sources = (None, [])
    item = next(item for item in window.review_items() if item.kind == "source")
    window.review_act(item, "primary")
    assert window.commstat_path.text() == str(new) and window.store.get_setting("commstat.database") == str(new)
    assert not [item for item in window.review_items() if item.kind == "source"]
