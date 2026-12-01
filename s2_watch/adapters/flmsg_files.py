import re
from dataclasses import replace
from datetime import timedelta, datetime, timezone
from pathlib import Path

from s2_watch.adapters.base import ApplicationAdapter
from s2_watch.models import Message


# The form inside a FLMSG file (its first <tag> after <flmsg>), in words.
FORM_KINDS = {
    "blankform": "Blank form (free text in a form)",
    "plaintext": "Plain text form",
    "ics213": "ICS-213 general message",
    "radiogram": "ARRL radiogram",
    "csvform": "CSV form",
    "customform": "Custom form",
}


def header_stamp(text: str) -> datetime | None:
    """A FLMSG header's time: YYYYDDMMhhmmss in UTC (20263011040052 is 30 Nov 2026 04:00:52Z)."""
    try:
        return datetime.strptime(text, "%Y%d%m%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_header(content: str) -> dict[str, str]:
    """Who and when from a FLMSG file's header: ``hdr_fm`` is the station that last sent it,
    ``hdr_ed`` the one that last edited it (usually its author), and the form it uses."""
    header: dict[str, str] = {}
    version = re.match(r"\s*<flmsg>\s*(\S+)", content)
    if version:
        header["flmsg_version"] = version.group(1)
    for tag, who, when in (("fm", "sender", "sent_at"), ("ed", "edited_by", "edited_at")):
        found = re.search(rf":hdr_{tag}:\d+\s*\n?\s*(\S+)[ \t]*(\d{{14}})?", content)
        if found:
            header[who] = found.group(1)
            stamp = header_stamp(found.group(2) or "")
            if stamp is not None:
                header[when] = stamp.isoformat()
    kind = re.search(r"^<(\w+)>\s*$", content[content.find("\n") + 1:], re.M)
    if kind and kind.group(1).lower() != "flmsg":
        header["form_kind"] = FORM_KINDS.get(kind.group(1).lower(), kind.group(1))
    return header


def find_file(fields: dict, directory: str | Path | None) -> Path | None:
    """The FLMSG file a message came from, if it is still on disk."""
    candidates = [fields.get("path", "")]
    if directory and fields.get("filename"):
        candidates.append(str(Path(directory).expanduser() / fields["filename"]))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def source_lines(fields: dict, directory: str | Path | None, format_time=None) -> list[str]:
    """The FLMSG source of a message, for showing in full: who sent and wrote it, when, the
    form, the file, and the whole file as received."""
    path = find_file(fields, directory)
    content = path.read_text(encoding="utf-8", errors="replace") if path else ""
    header = {**fields, **parse_header(content)} if content else dict(fields)
    show = format_time or (lambda when: when.strftime("%d %b %Y %H:%MZ"))

    def at(key: str) -> str:
        return show(datetime.fromisoformat(header[key])) if header.get(key) else "time not given"

    lines = ["FLMSG source:"]
    if header.get("sender"):
        lines.append(f"  Sent by:        {header['sender']}  ({at('sent_at')})")
    if header.get("edited_by"):
        lines.append(f"  Last edited by: {header['edited_by']}  ({at('edited_at')})")
    form = header.get("form_kind") or ""
    if header.get("form") and header.get("form") != header.get("type"):
        form = f"{form}: {header['form']}" if form else header["form"]
    lines.append(f"  Form:           {form or header.get('type', 'unknown')}")
    if header.get("flmsg_version"):
        lines.append(f"  FLMSG version:  {header['flmsg_version']}")
    if header.get("digest_item"):
        lines.append(f"  This item:      {header['digest_item']} in the file below")
    if path:
        lines += [f"  File:           {path}", "", "Whole file as received:", content.rstrip()]
    else:
        lines.append(f"  File:           {header.get('filename', '?')} (no longer in the FLMSG folder)")
    return lines


class FLMSGFileAdapter(ApplicationAdapter):
    """Reads newly created FLMSG message files from an ICS message directory."""

    application_name = "FLMSG"
    SUPPORTED_SUFFIXES = {".k2s", ".b2s", ".wrap"}

    def __init__(self, directory: str | Path, lookback: timedelta | None = None) -> None:
        self.directory = Path(directory).expanduser()
        self.status = "Disconnected"
        self.last_error: str | None = None
        self._seen: dict[str, tuple[int, int]] = {}
        self.lookback = lookback

    def read_messages(self) -> list[Message]:
        if not self.directory.exists():
            self.status = "Directory not found"
            return []
        messages: list[Message] = []
        try:
            files = sorted(
                (path for path in self.directory.iterdir() if path.suffix.lower() in self.SUPPORTED_SUFFIXES),
                key=lambda path: path.stat().st_mtime_ns,
            )
            for path in files:
                stat = path.stat()
                if self.lookback and datetime.fromtimestamp(stat.st_mtime, timezone.utc) < datetime.now(timezone.utc) - self.lookback:
                    self._seen[str(path)] = (stat.st_ino, stat.st_mtime_ns)
                    continue
                signature = (stat.st_ino, stat.st_mtime_ns)
                if self._seen.get(str(path)) == signature:
                    continue
                content = path.read_text(encoding="utf-8", errors="replace")
                # FLMSG files carry no reliable receive time; the file's is when it arrived here.
                messages.append(replace(self._parse(path, content),
                                        received_at=datetime.fromtimestamp(stat.st_mtime, timezone.utc)))
                self._seen[str(path)] = signature
        except OSError as error:
            self.status = "Directory unavailable"
            self.last_error = str(error)
            return []
        self.status = "Connected"
        self.last_error = None
        return messages

    def _parse(self, path: Path, content: str) -> Message:
        form_match = re.search(r":mg:\d+\s+CUSTOM_FORM,([^\s]+)", content)
        sender_match = re.search(r":hdr_fm:\d+\s+\n?([^\s]+)", content)
        form_name = form_match.group(1) if form_match else path.suffix.lstrip(".").upper()
        body_match = re.search(r":mg:\d+\s+(.*)", content, re.DOTALL)
        body = body_match.group(1).strip() if body_match else content.strip()
        if body.startswith("[WRAP:"):
            body = re.sub(r"^\[WRAP:[^\]]*\]\s*", "", body, flags=re.DOTALL).strip()
        fields = {
            "type": path.suffix.lstrip(".").upper(),
            "form": form_name,
            "sender": sender_match.group(1) if sender_match else "",
            "filename": path.name,
            "path": str(path),
        }
        fields.update({key: value for key, value in parse_header(content).items() if key != "sender"})
        if body.startswith("CUSTOM_FORM,"):
            # A SitRep, StatRep or other custom form: its fields by their labels (s2_watch.flmsg_forms).
            from s2_watch.flmsg_forms import decode, message_fields

            decoded = decode(body)
            if decoded is not None:
                fields.update(message_fields(decoded))
        return Message(self.application_name, body, fields=fields)

    def close(self) -> None:
        self.status = "Closed"
