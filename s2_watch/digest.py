"""Split multi-item digests (weekly briefings, bulletins, news roundups) into items.

A digest such as "MAGNET WEEKLY BRIEFING" carries a dozen unrelated items from several
states. Treated as one report it gets one category, one place and one official
confirmation, each taken from a different item. Split, every item gets its own.

Items start with a state prefix ("MN — …", "MI/WI - …"), a section heading
("CIVIL UNREST: …"), or a bullet/number; other lines continue the previous item.

Only a digest is split: one that says so in its heading (snapshot, bulletin, briefing,
roundup, news, "PRIORITY ITEMS", "PERIOD 01-08 NOV", "ALL REGIONS", or in its file name),
or whose items name different states.
A single incident written as a list (a SITREP's numbered points) stays one report. FLMSG
custom forms keep the body in one field with line breaks written as a literal "\\n".
"""

import re
from dataclasses import replace

from s2_watch.models import Message

MIN_ITEMS = 3
MIN_LENGTH = 200
_STATES = (
    "AL|AK|AZ|AR|CA|CO|CT|DE|DC|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|"
    "OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|PR|GU|VI"
)
_STATE_ITEM = re.compile(rf"^(?:{_STATES})(?:\s*/\s*(?:{_STATES}))*\s*[-—–:]\s*\S")
_SECTION_ITEM = re.compile(r"^([A-Z][A-Z &/]{2,30}):\s+(\S.*)$")
_BULLET_ITEM = re.compile(r"^(?:[-•*▪►]|\d{1,2}[.)])\s+(\S.*)$")
_FORM_FIELD = re.compile(r"^L\d{2},(.*)$")
# What a digest calls itself in its heading.
_DIGEST_WORDS = re.compile(
    r"\b(?:snapshot|bulletin|briefing|digest|round-?up|news(?:letter)?|weekly|period\s+\d+|all\s+regions"
    r"|priority\s+items|key\s+items|highlights)\b",
    re.IGNORECASE)
_STATE_CODE = re.compile(rf"^({_STATES})\b")


def _unescape(text: str) -> str:
    return text.replace("\\n", "\n").replace('\\"', '"')


def _digest_body(text: str) -> str:
    if text.startswith("CUSTOM_FORM"):
        # FLMSG custom form: the body is the longest "Lnn," field.
        fields = [match.group(1) for line in text.split("\n") if (match := _FORM_FIELD.match(line))]
        return _unescape(max(fields, key=len)) if fields else ""
    return _unescape(text)


def _is_digest(header: list[str], items, message: Message) -> bool:
    """Several unrelated items, not one incident's points: the message calls itself a digest,
    or its items are in different states."""
    heading = " ".join(header + [message.fields.get("subject") or "",
                                 (message.fields.get("filename") or "").replace("_", " ")])
    if _DIGEST_WORDS.search(heading):
        return True
    if any("ALL REGIONS" in (section or "").upper() or "ALL REGIONS" in " ".join(lines[:1]).upper()
           for section, lines in items):
        return True
    states = {match.group(1) for _section, lines in items if (match := _STATE_CODE.match(lines[0]))}
    return len(states) >= 2


def split_digest(message: Message) -> list[Message] | None:
    """The digest's items as separate messages, or None when the message is not a digest."""
    if len(message.raw_content) < MIN_LENGTH:
        return None
    body = _digest_body(message.raw_content)
    header: list[str] = []
    items: list[tuple[str, list[str]]] = []   # (section heading, lines)
    for raw_line in body.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        section = _SECTION_ITEM.match(line)
        bullet = _BULLET_ITEM.match(line)
        if _STATE_ITEM.match(line):
            items.append(("", [line]))
        elif section and not _STATE_ITEM.match(line):
            items.append((section.group(1).strip().title(), [section.group(2)]))
        elif bullet:
            items.append(("", [bullet.group(1)]))
        elif items:
            items[-1][1].append(line)
        else:
            header.append(line)
    if len(items) < MIN_ITEMS or not _is_digest(header, items, message):
        return None
    # Its title: the first real heading line, not FLMSG's "BEG FLMSG DE MAGNET S2" envelope.
    titled = [line for line in header if not re.match(r"^(?:BEG|END)\s+FLMSG\b", line, re.IGNORECASE)]
    title = next((line for line in titled if len(line) > 8), titled[0] if titled else "Digest")
    title = re.sub(r"^This is the\s+", "", title, flags=re.IGNORECASE).rstrip(".")[:90]
    parent_id = message.fields.get("message_id") or message.fields.get("filename") or message.received_at.isoformat()
    from s2_watch.exercise import exercise_kind

    drill = exercise_kind(message)     # a digest marked EXERCISE marks every item
    parts = []
    for index, (section, lines) in enumerate(items, start=1):
        text = " ".join(lines)
        fields = dict(message.fields)
        if fields.get("form_fields"):
            # A bulletin sent on a SitRep form: where, what and how urgent were the form's, not each item's.
            from s2_watch.flmsg_forms import ROLES, WHOLE_MESSAGE_FIELDS

            for role, _names in ROLES:
                if role not in WHOLE_MESSAGE_FIELDS:
                    fields.pop(role, None)
            fields.pop("conditions", None)
        fields.update({
            "message_id": f"{parent_id}#{index}",
            "digest": title,
            "digest_item": f"{index} of {len(items)}",
        })
        if section:
            fields["section"] = section
        if drill:
            fields["exercise"] = drill
        parts.append(replace(message, raw_content=text, fields=fields))
    return parts


def digest_label(message: Message) -> str:
    """ "from “MAGNET WEEKLY BRIEFING …” (item 3 of 15, section Cyber)", or "" for other messages."""
    if not message.fields.get("digest"):
        return ""
    section = f", section {message.fields['section']}" if message.fields.get("section") else ""
    return f"from “{message.fields['digest']}” (item {message.fields.get('digest_item', '?')}{section})"
