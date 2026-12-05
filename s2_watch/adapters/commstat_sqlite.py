import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from s2_watch.adapters.base import ApplicationAdapter
from s2_watch.models import Message
from s2_watch.time_utils import is_recent, parse_source_time


class CommstatSQLiteAdapter(ApplicationAdapter):
    """Reads newly inserted records from the legacy Commstat traffic database."""

    application_name = "Commstat"

    def __init__(self, database_path: str | Path, lookback: timedelta | None = None) -> None:
        self.database_path = Path(database_path).expanduser()
        self.status = "Disconnected"
        self.last_error: str | None = None
        self._last_ids = {"messages": 0, "alerts": 0, "statrep": 0}
        self.lookback = lookback

    def read_messages(self) -> list[Message]:
        if not self.database_path.exists():
            self.status = "Database not found"
            return []
        try:
            with sqlite3.connect(f"file:{self.database_path}?mode=ro", uri=True, timeout=0.5) as connection:
                connection.row_factory = sqlite3.Row
                rows = []
                queries = {
                    "messages": "id, datetime, from_callsign, target, message, msg_id",
                    "alerts": "id, datetime, from_callsign, target, title, message, color, alert_id",
                    "statrep": "id, datetime, from_callsign, target, comments, grid, scope, sr_id",
                }
                conditions = ", ".join(("map", "power", "water", "med", "telecom", "travel", "internet", "fuel",
                                        "food", "crime", "civil", "political"))
                full = {
                    "statrep": f"id, datetime, from_callsign, target, comments, grid, scope, sr_id, {conditions}",
                }
                for table, columns in queries.items():
                    found = []
                    # How each came ("source"), and a StatRep's conditions; an older Commstat lacks them.
                    options = [option for option in (full.get(table), columns) if option]
                    options = [f"{option}, source" for option in options] + options
                    for chosen in options:
                        try:
                            found = connection.execute(
                                f"SELECT {chosen} FROM {table} WHERE id > ? ORDER BY id",
                                (self._last_ids[table],),
                            ).fetchall()
                            break
                        except sqlite3.OperationalError:
                            found = []
                    rows.extend((table, row) for row in found)
        except sqlite3.Error as error:
            self.status = "Database unavailable"
            self.last_error = str(error)
            return []
        self.status = "Connected"
        self.last_error = None
        messages = []
        for table, row in sorted(rows, key=lambda item: int(item[1]["id"])):
            self._last_ids[table] = max(self._last_ids[table], int(row["id"]))
            if self.lookback and not is_recent(row["datetime"], self.lookback):
                continue
            fields = {
                "type": table.upper(),
                "sender": row["from_callsign"] or "",
                "recipient": row["target"] or "",
            }
            if "source" in row.keys():
                from s2_watch.delivery import commstat_path

                path = commstat_path(row["source"])
                if path:
                    fields["path"] = path
                if str(row["source"]) == "3":
                    fields["server_only"] = "1"
            if table == "messages":
                content = row["message"] or ""
                fields["message_id"] = row["msg_id"] or ""
            elif table == "alerts":
                content = f"{row['title'] or ''}: {row['message'] or ''}".strip(": ")
                fields.update({"alert_id": row["alert_id"] or "", "severity": str(row["color"] or "")})
            else:
                content = row["comments"] or ""
                fields.update({"grid": row["grid"] or "", "scope": row["scope"] or "", "message_id": row["sr_id"] or ""})
                if "power" in row.keys():
                    from s2_watch.form_reports import commstat_conditions

                    codes = commstat_conditions(row[name] for name in ("map", "power", "water", "med", "telecom",
                                                                       "travel", "internet", "fuel", "food", "crime",
                                                                       "civil", "political"))
                    if codes:
                        fields["conditions"] = codes
            messages.append(
                Message(
                    self.application_name,
                    content,
                    received_at=parse_source_time(row["datetime"]) or datetime.now(timezone.utc),
                    fields=fields,
                )
            )
        return messages

    def close(self) -> None:
        self.status = "Closed"
