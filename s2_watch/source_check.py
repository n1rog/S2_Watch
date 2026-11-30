"""A source database that stopped changing because the application moved on.

Commstat 5 installed itself in ~/MyApps/Commstat-5 with its own traffic.db3; S2 Watch went on
reading ~/MyApps/Commstat/traffic.db3, which no longer changed, and nothing from Commstat
arrived for three weeks. ``newer_copy`` finds such a move: the configured database is a day
or more old (or gone), and a database of the same name in a sibling folder named like it
(Commstat-5, MagCommstat2, VarAC_v12...) has changed within the day.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

STALE_AFTER = timedelta(days=1)
_VERSION = re.compile(r"[-_. ]*v?\d[\d.]*$", re.IGNORECASE)


@dataclass(frozen=True)
class MovedSource:
    application: str
    configured: str
    newer: str
    configured_changed: datetime | None    # None: the configured database is gone
    newer_changed: datetime


def _changed(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    except OSError:
        return None


def newer_copy(path: str | Path, now: datetime | None = None) -> tuple[Path, datetime | None, datetime] | None:
    """(the newer database, when the configured one changed, when the newer one changed), or None."""
    now = now or datetime.now(timezone.utc)
    configured = Path(path).expanduser()
    if not configured.name or configured.parent == configured.parent.parent:
        return None
    changed = _changed(configured)
    if changed is not None and now - changed < STALE_AFTER:
        return None                      # still in use
    folder = configured.parent
    stem = (_VERSION.sub("", folder.name) or folder.name).casefold()
    try:
        siblings = [entry for entry in folder.parent.iterdir()
                    if entry.is_dir() and entry != folder and entry.name.casefold().startswith(stem)]
    except OSError:
        return None
    best = None
    for sibling in siblings:
        candidate = sibling / configured.name
        candidate_changed = _changed(candidate) if candidate.is_file() else None
        if candidate_changed is None or now - candidate_changed >= STALE_AFTER:
            continue
        if best is None or candidate_changed > best[1]:
            best = (candidate, candidate_changed)
    if best is None:
        return None
    return best[0], changed, best[1]


def moved_sources(paths: dict[str, str], now: datetime | None = None) -> list[MovedSource]:
    """For each application -> configured database, those that have a newer copy elsewhere."""
    moved = []
    for application, path in paths.items():
        if not path:
            continue
        found = newer_copy(path, now)
        if found is not None:
            newer, configured_changed, newer_changed = found
            moved.append(MovedSource(application, str(Path(path).expanduser()), str(newer), configured_changed,
                                     newer_changed))
    return moved
