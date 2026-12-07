"""Radio traffic as an operator reads it: one row per report however many copies arrived
(Commstat and MagCommstat each carry the same QST), who sent it to whom, what kind it is
(SitRep, StatRep, QST, alert...), where, the form's own details, and a digest's items under it.

Everything here is plain data (the Radio tab, s2_watch.ui.radio_view, shows it), built from
the saved messages (``SQLiteStore.radio_traffic``).
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import datetime

from s2_watch.models import Message

NOT_RADIO = ("OSINT",)
KINDS = {
    "SITREP": "SitRep", "STATREP": "StatRep", "SPOTREP": "SpotRep", "ALERT": "Alert", "QST": "QST",
    "DIGEST": "Digest", "BULLETIN": "Bulletin", "FORM": "Form", "PIN": "Map pin", "BREVITY": "Brevity",
    "RFI": "RFI", "MESSAGE": "Message",
}
# The Radio tab's filters: (key, label).
FILTERS = (
    ("all", "All"),
    ("mine", "My traffic"),
    ("qst", "QSTs & alerts"),
    ("reports", "SitReps & StatReps"),
    ("stations", "Stations"),
)
_QST = re.compile(r"^\W*(?:QST|CQ\s+QST)\b", re.IGNORECASE)
_RFI = re.compile(r"^\W*RFI\s+\d+", re.IGNORECASE)
_CALL = re.compile(r"\b(?:[A-Z]{1,2}\d[A-Z]{1,4}|\d[A-Z]\d[A-Z]{1,3})\b")


@dataclass(frozen=True)
class Copy:
    source: str
    received_at: datetime
    message_id: int
    message: Message


@dataclass
class RadioItem:
    key: str
    message: Message                           # its first copy (a form decoded)
    copies: list[Copy] = field(default_factory=list)
    report_id: int | None = None
    event_id: int | None = None
    newsworthy: bool = False
    category: str = "routine"
    urgency: str = "low"
    exercise: str = ""
    state: str = ""
    children: list["RadioItem"] = field(default_factory=list)
    region: int | None = None                  # its report's MARS region and point (the coverage)
    point: tuple | None = None

    @property
    def covered(self) -> bool:
        """Whether its place is in the coverage (Configuration → Coverage): a report placed in a
        country not ticked hides; one placed nowhere shows."""
        from s2_watch import world

        return world.everything_covered() or world.covers(world.place_area(self.state, self.region, self.point))

    @property
    def when(self) -> datetime:
        return min((copy.received_at for copy in self.copies), default=self.message.received_at)

    @property
    def sources(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(copy.source for copy in self.copies)) or (self.message.source_application,)

    @property
    def routes(self) -> tuple[str, ...]:
        """Each copy's application and how it came: "Commstat (server)", "MagCommstat (IC-705)"."""
        from s2_watch.delivery import label

        return tuple(dict.fromkeys(label(copy.message) for copy in self.copies)) or (label(self.message),)

    @property
    def heard_on_air(self) -> bool:
        """Whether this station's own rig heard a copy (not only a network's server)."""
        from s2_watch.delivery import on_air

        return any(on_air(copy.message) for copy in self.copies) or (not self.copies and on_air(self.message))

    @property
    def kind(self) -> str:
        return kind_of(self.message)

    @property
    def sender(self) -> str:
        return sender_of(self.message)

    @property
    def recipient(self) -> str:
        return recipient_of(self.message)

    @property
    def text(self) -> str:
        return text_of(self.message)

    @property
    def garbled(self) -> bool:
        return garbled(self.text) or any(child.garbled for child in self.children)


def _js8(message: Message) -> dict:
    text = message.raw_content.strip()
    if message.source_application != "JS8Call" or not text.startswith("{"):
        return {}
    try:
        record = json.loads(text)
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def enrich(message: Message) -> Message:
    """The message with a FLMSG form's fields decoded (saved before S2 Watch read forms)."""
    if message.raw_content.lstrip().startswith("CUSTOM_FORM,") and "form_fields" not in message.fields:
        from s2_watch.flmsg_forms import decode, message_fields

        decoded = decode(message.raw_content)
        if decoded is not None:
            keep = {key: value for key, value in message.fields.items() if key != "sender" or not value}
            return replace(message, fields={**message_fields(decoded), **keep,
                                            "sender": message.fields.get("sender", "")})
    return message


def kind_of(message: Message) -> str:
    fields = message.fields
    kind = fields.get("type", "").upper()
    if fields.get("digest_parent"):
        return "DIGEST"
    if fields.get("report") in ("SITREP", "SPOTREP", "STATREP"):
        return fields["report"]
    text = text_of(message)
    if _QST.match(text):                        # a QST, however it was sent (K9DGY's come as StatReps too)
        return "QST"
    if "STATREP" in kind:
        return "STATREP"
    if kind == "ALERTS":
        return "ALERT"
    if _RFI.match(text):
        return "RFI"
    if kind == "BULLETIN":
        return "BULLETIN"
    if kind == "MAP_PINS":
        return "PIN"
    if "BREVITY" in kind:
        return "BREVITY"
    if fields.get("report"):
        return "FORM"
    return "MESSAGE"


def sender_of(message: Message) -> str:
    fields = message.fields
    found = fields.get("from") or fields.get("sender") or _js8(message).get("FROM") or ""
    if not found and fields.get("station"):
        found = fields["station"].split("-")[0]
    if not found:                               # "W8UFO: @MAGNET ..." (JS8 text)
        lead = re.match(r"\s*([A-Z0-9/]{3,10}):", message.raw_content)
        found = lead.group(1) if lead else ""
    return str(found).strip().upper()


def recipient_of(message: Message) -> str:
    fields = message.fields
    found = fields.get("recipient") or fields.get("group") or _js8(message).get("TO") or ""
    if not found:
        lead = re.match(r"\s*[A-Z0-9/]{3,10}:\s+(@?[A-Z0-9/]{2,12})\b", message.raw_content)
        found = lead.group(1) if lead else ""
    return str(found).strip()


def text_of(message: Message) -> str:
    from s2_watch.analysis.ollama import readable_text

    return readable_text(message).strip()


def where_of(message: Message, state: str = "") -> str:
    """The place the message gives: its state and grid square."""
    fields = message.fields
    grid = fields.get("report_grid") or fields.get("grid") or _js8(message).get("GRID", "") or ""
    place = fields.get("state") or state or ""
    return " · ".join(part for part in (place.strip(), str(grid).strip()) if part)


def details_of(item: RadioItem) -> str:
    """The form's own judgement in a line: "Priority · New · Infrastructure · Trusted / Medium",
    a StatRep's conditions ("Power Red, Comms Yellow" or "All Green"), a digest's item count."""
    from s2_watch.form_reports import conditions

    fields = item.message.fields
    if item.kind == "DIGEST":
        count = len(item.children)
        reports = sum(1 for child in item.children if child.report_id is not None)
        damaged = [child.message.fields.get("digest_item", "?").split()[0] for child in item.children if child.garbled]
        return " · ".join(part for part in (
            f"{count} item{'s' if count != 1 else ''}",
            f"{reports} kept as reports" if reports != count else "",
            f"⚠ item{'s' if len(damaged) > 1 else ''} {', '.join(damaged)} garbled in reception: ask for a repeat"
            if damaged else "") if part)
    if item.message.fields.get("digest_item") and not item.report_id:
        return "not kept: no watch form matched" + (" · ⚠ garbled in reception" if item.garbled else "")
    parts = [fields.get(key, "") for key in ("precedence", "incident_status", "form_category", "trust")]
    found = conditions(item.message)
    if found:
        bad = [f"{label} {colour}" for label, _value, colour in found if colour in ("Red", "Yellow")]
        known = [colour for _label, _value, colour in found if colour != "Unknown"]
        parts.append(", ".join(bad) if bad else "All Green" if known else "")
    if item.kind == "ALERT" and fields.get("severity"):
        parts.append(f"severity {fields['severity']}")
    if fields.get("scope"):
        parts.append(fields["scope"])
    if item.garbled:
        parts.append("⚠ garbled in reception")
    return " · ".join(part for part in parts if part)


def garbled(text: str) -> bool:
    """Characters radio reception mangled: control characters, undecodable bytes (shown as �)."""
    for character in text:
        if character == "�":
            return True
        if unicodedata.category(character) == "Cc" and character not in "\n\r\t":
            return True
    return False


def _parent_key(message: Message) -> str:
    return message.fields.get("message_id") or message.fields.get("filename") or ""


def group(rows) -> list[RadioItem]:
    """Saved radio messages (dicts from ``SQLiteStore.radio_traffic``, oldest first) as items,
    newest first: copies of one report folded, a digest's items under it."""
    items: dict[str, RadioItem] = {}
    digests: dict[str, RadioItem] = {}
    pending_items: list[tuple[str, RadioItem]] = []
    for row in rows:
        message = enrich(row["message"])
        copy = Copy(message.source_application, message.received_at, row["message_id"], message)
        if message.fields.get("digest_parent"):
            item = RadioItem(f"digest:{row['message_id']}", message, [copy])
            parent = _parent_key(message)
            known = digests.get(f"{message.source_application}|{parent}")
            if known is not None:              # the same digest again (a re-read): one row
                known.copies.append(copy)
                continue
            digests[f"{message.source_application}|{parent}"] = item
            items[item.key] = item
            continue
        key = f"report:{row['report_id']}" if row.get("report_id") is not None else f"message:{row['message_id']}"
        item = items.get(key)
        if item is None:
            item = RadioItem(key, message, [], row.get("report_id"), row.get("event_id"),
                             bool(row.get("newsworthy")), row.get("category") or "routine",
                             row.get("urgency") or "low", row.get("exercise") or "", row.get("state") or "",
                             region=row.get("region"), point=row.get("point"))
            items[key] = item
            if message.fields.get("digest_item"):
                pending_items.append((f"{message.source_application}|"
                                      f"{(message.fields.get('message_id') or '').split('#')[0]}", item))
        item.copies.append(copy)
    for parent, item in pending_items:
        digest = digests.get(parent)
        if digest is not None and item.key in items:
            digest.children.append(items.pop(item.key))
    for digest in digests.values():
        # Every item of the digest, from the message itself: those kept as reports, and the rest
        # (which no watch form kept, perhaps listed in Possible Misses).
        from s2_watch.digest import split_digest

        kept = {child.message.fields.get("digest_item"): child for child in digest.children}
        whole = split_digest(replace(digest.message, fields={
            key: value for key, value in digest.message.fields.items() if key != "digest_parent"})) or []
        children = []
        for part in whole:
            number = part.fields.get("digest_item")
            children.append(kept.pop(number, None) or RadioItem(f"{digest.key}#{number}", part, [
                Copy(part.source_application, digest.when, digest.copies[0].message_id, part)]))
        digest.children = children + list(kept.values())
        digest.children.sort(key=lambda child: int((child.message.fields.get("digest_item") or "0").split()[0] or 0))
    return sorted(items.values(), key=lambda item: item.when, reverse=True)


def default_nets(items, my_call: str) -> list[str]:
    """The groups the operator sends to (@MAGNET, @GHOSTNET), most used first."""
    counts: dict[str, int] = {}
    for item in items:
        if my_call and item.sender == my_call.upper() and item.recipient.startswith("@"):
            counts[item.recipient.upper()] = counts.get(item.recipient.upper(), 0) + 1
    return sorted(counts, key=lambda group: -counts[group])


def addressed(item: RadioItem, calls) -> bool:
    """Sent to or by one of ``calls`` (call signs or @groups); MR09-style region groups too."""
    wanted = {call.strip().upper().lstrip("@") for call in calls if call.strip()}
    if not wanted:
        return False
    names = {part.lstrip("@").upper() for part in re.split(r"[\s,;]+", item.recipient) if part}
    names.add(item.sender.upper())
    return bool(names & wanted)


def matches(item: RadioItem, chosen: str, my_call: str = "", nets=(), station: str = "") -> bool:
    if station and not addressed(item, [station]):
        return False
    if chosen == "mine":
        return addressed(item, [my_call, *nets])
    if chosen == "qst":
        return item.kind in ("QST", "ALERT", "BULLETIN")
    if chosen in ("reports", "stations"):
        return item.kind in ("SITREP", "STATREP", "SPOTREP")
    return True


def station_board(items) -> list[RadioItem]:
    """Each station's latest StatRep, newest first."""
    latest: dict[str, RadioItem] = {}
    for item in items:
        if item.kind == "STATREP" and item.sender:
            known = latest.get(item.sender)
            if known is None or item.when > known.when:
                latest[item.sender] = item
    return sorted(latest.values(), key=lambda item: item.when, reverse=True)


def calls_in(text: str) -> list[str]:
    """Call signs a text names."""
    return list(dict.fromkeys(_CALL.findall(text.upper())))
