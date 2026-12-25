"""FLMSG custom forms (MAGNET and AmRRON SitReps, StatReps, SpotReps, general messages) read
by their fields' labels instead of as ``L01,…`` lines.

A custom form arrives as ``CUSTOM_FORM,magnet_sitrep_V1.1.1.html`` followed by one
``Lnn,value`` line per field. What ``L03`` means is in the form's HTML: its label ("3. Message
Precedence") and, for a list, its choices (AmRRON sends ``R`` for Routine; a StatRep's empty
value is Green). Stations use old and new versions of a form side by side, and versions number
their fields differently (MAGNET's 1.1.2 StatRep and General dropped Precedence, so 1.1.1's L02
is 1.1.2's L03), so each message is read with the version it names. S2 Watch carries every
version it knows (``data/flmsg_forms.json``, made by ``tools/make_flmsg_forms.py``), FLMSG's
``~/.nbems/CUSTOM`` folder adds the ones installed here, and a version S2 Watch doesn't have is
read with the nearest one that fits its message.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).parent / "data" / "flmsg_forms.json"
CUSTOM_FOLDER = Path.home() / ".nbems" / "CUSTOM"
_VERSION = re.compile(r"[_\- ]?v(\d+(?:\.\d+)*)$", re.IGNORECASE)
_TAG = re.compile(r"<(input|select|textarea)\b([^>]*)>", re.IGNORECASE)
_FIELD_ID = re.compile(r"^L\d+[a-z]?$")
_LINE = re.compile(r"^(L\d+[a-z]?),(.*)$")
# A StatRep condition's choices, by their first word: MAGNET's "Present / Unstable / Outage"
# are its Green / Yellow / Red.
CONDITION_WORDS = {
    "Green": ("green", "present", "normal", "clear", "adequate", "stable", "functional", "open", "available"),
    "Yellow": ("yellow", "unstable", "limited", "restricted", "intermittent", "sporadic", "degraded", "partial"),
    "Red": ("red", "outage", "down", "blocked", "critical", "lost", "none", "closed", "out"),
    "Unknown": ("unknown",),
}


def condition_colour(text: str) -> str | None:
    """Green, Yellow, Red or Unknown for a condition's choice, by its first word; None for others."""
    found = re.match(r"[a-z]+", text.strip().casefold())
    word = found.group(0) if found else ""
    return next((colour for colour, words in CONDITION_WORDS.items() if word in words), None)

# What a field is for, from words in its label (the first that matches wins).
ROLES = (
    ("recipient", ("to",)),
    ("from", ("from",)),
    ("precedence", ("precedence",)),
    ("incident_status", ("status",)),
    ("form_category", ("category",)),
    ("trust", ("trust", "confidence")),
    ("news_source", ("news source", "source")),
    ("region", ("region",)),
    ("state", ("state",)),
    ("country", ("country",)),
    ("report_grid", ("grid",)),
    ("area_size", ("area size", "size and scope", "size")),
    ("expires", ("expiration", "expires")),
    ("dtg", ("dtg", "date/time")),
    ("subject", ("subject",)),
    ("narrative", ("narrative", "message", "remarks", "comments", "describe")),
)
# Choices that mean "not chosen" ("--Please Select--", "Cat Not SELECTED").
_UNCHOSEN = re.compile(r"^\s*(?:--|.*\bnot selected\b|select\b)", re.IGNORECASE)


def choose(form_field: FormField, value: str) -> str | None:
    """The choice ``value`` stands for: the choice itself, its code (AmRRON's ``R``), or a short
    form older versions sent (``T`` for Trusted, ``TM`` for Trusted / Medium, ``G`` for Green,
    ``10`` for MR10); a short code it doesn't list as sent; "" for a choice left unmade; None
    for words that are no choice at all (a field of another version)."""
    value = value.strip()
    if _UNCHOSEN.match(value):
        return ""
    options = form_field.options
    for key, shown in options.items():
        if value == key or value.casefold() == key.casefold() or value.casefold() == shown.casefold():
            return "" if _UNCHOSEN.match(shown) else _plain(shown)
    if not value or len(value) > 4:
        return None
    folded = value.casefold()
    shown_choices = [_plain(shown) for shown in options.values() if shown and not _UNCHOSEN.match(shown)]

    def initials(shown: str) -> str:
        return "".join(word[0] for word in re.findall(r"[A-Za-z]+", shown)).casefold()

    matches = [shown for shown in shown_choices if initials(shown) == folded and len(folded) > 1] or \
              [shown for shown in shown_choices if shown.casefold().startswith(folded)] or \
              [shown for shown in shown_choices if folded.isdigit() and shown.casefold().endswith(folded.zfill(2))]
    if len(matches) == 1:
        return matches[0]                    # TM: Trusted / Medium; I: Infrastructure; 06: MR06
    firsts = {re.split(r"\s*/\s*", shown)[0] for shown in matches}
    if len(firsts) == 1:
        return firsts.pop()                  # T: Trusted (/ High, / Medium...)
    return value                             # a code the form doesn't list (TX for Texas): as sent


# MAGNET 1.1.2's precedence choices carry their prosign and meaning: "PP – Priority (ahead of
# routine, same day)" is shown as Priority, like the older forms' choices.
_PROSIGN_CHOICE = re.compile(r"^[A-Z]{2}\s*[–-]\s*(.+?)\s*\([^)]*\)$")


def _plain(shown: str) -> str:
    found = _PROSIGN_CHOICE.match(shown)
    return found.group(1) if found else shown


@dataclass(frozen=True)
class FormField:
    id: str
    label: str
    hint: str = ""
    kind: str = "text"                       # text, choice, long
    options: dict[str, str] = field(default_factory=dict)

    @property
    def colour(self) -> bool:
        """A StatRep condition: every choice is a Green, Yellow, Red (or Unknown) one."""
        choices = [text for text in self.options.values() if text and not _UNCHOSEN.match(text)]
        colours = {condition_colour(text) for text in choices}
        return len(choices) >= 2 and None not in colours and {"Green", "Red"} <= colours


@dataclass(frozen=True)
class FormDefinition:
    family: str                              # magnet_sitrep
    version: tuple[int, ...]
    file: str                                # magnet_sitrep_V1.1.1.html
    title: str
    fields: tuple[FormField, ...]

    @property
    def kind(self) -> str:
        return form_kind(self.family)

    def field(self, field_id: str) -> FormField | None:
        return next((item for item in self.fields if item.id == field_id), None)


@dataclass(frozen=True)
class DecodedForm:
    file: str                                # the form the message names
    definition: FormDefinition | None
    entries: tuple[tuple[str, str, str], ...]   # (field id, label, value as shown)
    roles: dict[str, str]
    conditions: tuple[tuple[str, str], ...] = ()   # StatRep (label, Green/Yellow/Red/Unknown)

    @property
    def kind(self) -> str:
        return self.definition.kind if self.definition else form_kind(self.file)

    @property
    def title(self) -> str:
        if self.definition and self.definition.title:
            return self.definition.title
        return form_family(self.file)[0].replace("_", " ").title()

    @property
    def narrative(self) -> str:
        return self.roles.get("narrative", "")


def form_family(name: str) -> tuple[str, tuple[int, ...]]:
    """("magnet_sitrep", (1, 1, 1)) for magnet_sitrep_V1.1.1.html; AMCON_BLANKv4.html is
    ("amcon_blank", (4,))."""
    stem = re.sub(r"\.html?$", "", Path(name).name.strip(), flags=re.IGNORECASE)
    stem = re.sub(r"(?:[ _-]?copy)+$|[-_ ]old$", "", stem, flags=re.IGNORECASE)
    found = _VERSION.search(stem)
    if not found:
        return stem.casefold(), ()
    return stem[:found.start()].casefold(), tuple(int(part) for part in found.group(1).split("."))


def form_kind(family: str) -> str:
    words = family.casefold().replace("situation report", "sitrep").replace("status report", "statrep")
    for word, kind in (("sitrep", "SITREP"), ("statrep", "STATREP"), ("spotrep", "SPOTREP"),
                       ("general", "GENERAL"), ("blank", "BLANK")):
        if word in words:
            return kind
    return "FORM"


def _organisation(name: str) -> str:
    found = re.match(r"[a-z]+", name.casefold())
    return found.group(0) if found else ""


def candidates(file: str, known: dict[str, list[FormDefinition]]) -> list[FormDefinition]:
    """The known versions of the form ``file`` names, the likeliest first: that version itself,
    then the nearest older ones, then the nearest newer ones. The form is found by its family,
    else by its organisation and kind ("MAGNET Situation Report (SitRep) v1.0.3.html" is a
    MAGNET SitRep)."""
    family, version = form_family(file)
    versions = known.get(family)
    if versions is None:
        organisation, kind = _organisation(file), form_kind(file)
        if kind == "FORM" or not organisation:
            return []
        versions = next((found for name, found in sorted(known.items())
                         if _organisation(name) == organisation and form_kind(name) == kind), [])
    if not version:                          # no version in its name: the newest first
        return sorted(versions, key=lambda item: item.version, reverse=True)
    older = sorted((item for item in versions if item.version <= version), key=lambda item: item.version, reverse=True)
    newer = sorted((item for item in versions if item.version > version), key=lambda item: item.version)
    return older + newer


def find_definition(file: str, known: dict[str, list[FormDefinition]]) -> FormDefinition | None:
    """The version of the form ``file`` names, or the nearest known one."""
    found = candidates(file, known)
    return found[0] if found else None


def _attribute(attributes: str, name: str) -> str:
    found = re.search(rf"""\b{name}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", attributes, re.IGNORECASE)
    return next((group for group in found.groups() if group is not None), "") if found else ""


def _words(markup: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


_MARKER = re.compile(r"(?:^|(?<=\s))\[?(\d{1,2}[a-z]?)(?:\]\.?|\.)\s+(?=[A-Za-z(])")


def _labels(words: str) -> list[tuple[str, str, str]]:
    """The numbered labels in a stretch of form text: (number, label, hint) for "3. Message
    Precedence: (What is the msg urgency)", "[2] FROM: (Sender)" or "4. To (Region/Callsign)"."""
    found = []
    markers = list(_MARKER.finditer(words))
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(words)
        segment = words[marker.end():end].strip()
        head, colon, rest = segment.partition(":")
        if not colon:
            head, rest = segment.split("(", 1)[0], segment[len(segment.split("(", 1)[0]):]
        hint_match = re.search(r"\(([^)]*)\)", head) or re.match(r"\s*\(([^)]*)\)", rest)
        label = re.sub(r"\s*\([^)]*\)\s*", " ", head).strip(" :-")
        if len(label) > 48:                 # running text, not a label
            continue
        label = label.title() if label.isupper() and len(label) > 3 else label
        found.append((marker.group(1).lower(), label, hint_match.group(1).strip() if hint_match else ""))
    return found


def parse_form(text: str, file: str) -> FormDefinition:
    """A form's fields from its HTML: label, hint and choices of each ``Lnn``."""
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    title_match = re.search(r"<title>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
    fields: list[FormField] = []
    pending: dict[str, tuple[str, str]] = {}   # numbered labels seen, not yet given to a field
    last = 0
    for match in _TAG.finditer(text):
        tag, attributes = match.group(1).lower(), match.group(2)
        field_id = _attribute(attributes, "name") or _attribute(attributes, "id")
        if not _FIELD_ID.match(field_id) or any(item.id == field_id for item in fields):
            continue
        before = re.sub(r"<option\b.*?</option>", " ", text[last:match.start()], flags=re.IGNORECASE | re.DOTALL)
        labels = _labels(_words(before))
        for number, label, hint in labels:
            pending[number] = (label, hint)
        number = field_id[1:].lstrip("0").lower() or "0"
        if number in pending:               # its own number: labels may sit apart from inputs
            label, hint = pending.pop(number)
        elif labels:
            label, hint = labels[-1][1], labels[-1][2]
            pending.pop(labels[-1][0], None)
        else:
            label, hint = field_id, ""
        options: dict[str, str] = {}
        end = match.end()
        if tag == "select":
            close = text.lower().find("</select>", match.end())
            following = _TAG.search(text, match.end())
            unclosed = following is not None and (close < 0 or following.start() < close)
            if unclosed:                    # a list left unclosed ends at the next field
                close = following.start()
            for option in re.finditer(r"<option\b([^>]*)>([^<]*)", text[match.end():close], re.IGNORECASE):
                shown = " ".join(html.unescape(option.group(2)).split())
                has_value = re.search(r"\bvalue\s*=", option.group(1), re.IGNORECASE)
                options[_attribute(option.group(1), "value") if has_value else shown] = shown
            end = match.end() if unclosed else close + len("</select>")   # its labels come after it
        kind = "choice" if tag == "select" else "long" if tag == "textarea" else "text"
        fields.append(FormField(field_id, label, hint, kind, options))
        last = end
    family, version = form_family(file)
    title = _words(title_match.group(1)) if title_match else ""
    return FormDefinition(family, version, Path(file).name, title, tuple(fields))


def _to_json(definition: FormDefinition) -> dict:
    return {"file": definition.file, "title": definition.title,
            "fields": [[item.id, item.label, item.hint, item.kind, item.options] for item in definition.fields]}


def _from_json(record: dict) -> FormDefinition:
    family, version = form_family(record["file"])
    return FormDefinition(family, version, record["file"], record.get("title", ""),
                          tuple(FormField(*item) for item in record["fields"]))


def by_family(definitions) -> dict[str, list[FormDefinition]]:
    """Every version of each form, oldest first; of two copies of one version, the first."""
    chosen: dict[tuple[str, tuple[int, ...]], FormDefinition] = {}
    for definition in definitions:
        chosen.setdefault((definition.family, definition.version), definition)
    families: dict[str, list[FormDefinition]] = {}
    for (family, _version), definition in sorted(chosen.items()):
        families.setdefault(family, []).append(definition)
    return families


def newest(definitions) -> dict[str, FormDefinition]:
    """The newest version of each form."""
    chosen: dict[str, FormDefinition] = {}
    for definition in definitions:
        known = chosen.get(definition.family)
        if known is None or definition.version > known.version:
            chosen[definition.family] = definition
    return chosen


def _copy(path: Path) -> bool:
    return bool(re.search(r"copy|old\b", path.stem, re.IGNORECASE))


def read_folder(folder: Path, archive: bool = True) -> list[FormDefinition]:
    """The forms in a folder and its ``Archive`` subfolder (FLMSG's place for old versions):
    those in the folder first, and of each folder's, copies ("… copy.html", "-OLD") last."""
    found = []
    paths: list[Path] = []
    for place in (folder, folder / "Archive") if archive else (folder,):
        try:
            paths += sorted((path for path in place.iterdir() if path.suffix.lower() in (".html", ".htm")),
                            key=lambda path: (_copy(path), path.name))
        except OSError:
            continue
    for path in paths:
        try:
            found.append(parse_form(path.read_text(encoding="utf-8", errors="replace"), path.name))
        except OSError:
            continue
    return found


@lru_cache(maxsize=4)
def versions(folder: str | None = str(CUSTOM_FOLDER)) -> dict[str, list[FormDefinition]]:
    """Every known version of each form: S2 Watch's own and those installed in ``folder``
    (S2 Watch's copy of a version comes first)."""
    carried = []
    try:
        carried = [_from_json(record) for record in json.loads(DATA.read_text(encoding="utf-8"))]
    except (OSError, ValueError):
        pass
    local = read_folder(Path(folder).expanduser()) if folder else []
    return by_family([*carried, *local])


def definitions(folder: str | None = str(CUSTOM_FOLDER)) -> dict[str, FormDefinition]:
    """The newest known version of each form."""
    return {family: found[-1] for family, found in versions(folder).items()}


def role_of(label: str) -> str | None:
    words = label.casefold()
    for role, names in ROLES:
        for name in names:
            if re.search(rf"(?<![a-z]){re.escape(name)}(?![a-z])", words):
                return role
    return None


def _unescape(value: str) -> str:
    return value.replace("\\n", "\n").replace('\\"', '"').strip()


def _misfits(definition: FormDefinition, values: list[tuple[str, str]]) -> int:
    """How many values are words where ``definition`` has a list: a sign it numbers its fields
    differently from the version that sent them."""
    return sum(1 for field_id, value in values
               if (form_field := definition.field(field_id)) and form_field.options
               and choose(form_field, value) is None)


def _fitting(found: list[FormDefinition], values: list[tuple[str, str]]) -> FormDefinition | None:
    """The first of the likely versions whose lists fit the message's values; None when none
    does (a version S2 Watch doesn't know, numbered differently: shown by field number)."""
    return next((definition for definition in found if _misfits(definition, values) < 2), None)


def decode(raw: str, folder: str | None = str(CUSTOM_FOLDER)) -> DecodedForm | None:
    """The form's fields with their labels and chosen values, or None when ``raw`` isn't a
    custom form. A form S2 Watch doesn't know still decodes, with its fields' numbers."""
    lines = raw.strip().split("\n")
    if not lines or not lines[0].startswith("CUSTOM_FORM,"):
        return None
    file = lines[0].split(",", 1)[1].strip()
    values: list[tuple[str, str]] = []
    for line in lines[1:]:
        found = _LINE.match(line)
        if found:
            values.append((found.group(1), found.group(2)))
        elif values:                       # a value that went on over a real line break
            values[-1] = (values[-1][0], f"{values[-1][1]}\n{line}")
    definition = _fitting(candidates(file, versions(folder)), values)
    order = {item.id: index for index, item in enumerate(definition.fields)} if definition else {}
    given = {field_id for field_id, _value in values}
    for form_field in definition.fields if definition else ():
        # FLMSG leaves out a list left at its first choice: a StatRep condition left Green.
        if form_field.colour and form_field.id not in given and "" in form_field.options:
            values.append((form_field.id, ""))
    values.sort(key=lambda pair: (order.get(pair[0], len(order)), pair[0]))
    entries, conditions, roles = [], [], {}
    longest = ("", "")
    for field_id, value in values:
        form_field = definition.field(field_id) if definition else None
        shown = _unescape(value)
        if form_field and form_field.options:
            chosen = choose(form_field, value)
            shown = shown if chosen is None else chosen
        elif _UNCHOSEN.match(shown):
            shown = ""
        label = form_field.label if form_field else field_id
        if form_field and form_field.colour:
            conditions.append((label, shown or "Not given"))
            entries.append((field_id, label, shown))
            continue
        if not shown:
            continue
        entries.append((field_id, label, shown))
        role = role_of(label) if form_field else None
        if role == "narrative" or (form_field and form_field.kind == "long"):
            if len(shown) > len(longest[1]):
                longest = (field_id, shown)
            continue
        if role and role not in roles:
            roles[role] = shown
    if not longest[1] and entries:          # a form S2 Watch doesn't know: its longest field
        longest = max(((field_id, value) for field_id, _label, value in entries), key=lambda pair: len(pair[1]))
    if longest[1]:
        roles["narrative"] = longest[1]
    return DecodedForm(file, definition, tuple(entries), roles, tuple(conditions))


# Fields describing the whole message, kept by each item of a digest; the rest (where, what
# category, how urgent) belong to the one incident a SitRep reports, not to a bulletin's items.
WHOLE_MESSAGE_FIELDS = ("report", "form_title", "from", "recipient", "dtg", "news_source", "trust", "form_fields")


def message_fields(decoded: DecodedForm) -> dict[str, str]:
    """The decoded form as message fields (strings): its kind, title, each role, and every
    labelled value (``form_fields``, JSON) for showing it as a card."""
    fields = {"report": decoded.kind, "form_title": decoded.title}
    fields.update({role: value for role, value in decoded.roles.items() if role != "narrative"})
    fields["form_fields"] = json.dumps([[label, value] for _id, label, value in decoded.entries
                                        if value != decoded.narrative])
    if decoded.conditions:
        fields["conditions"] = json.dumps(decoded.conditions)
    return fields


FILED_REPORTS = ("SITREP", "SPOTREP", "STATREP")


def form_text(raw: str) -> str | None:
    """A custom form's words for reading and analysis: its subject and narrative (and, for a
    SitRep its sender marked Resolved, that the situation is resolved); None for other text."""
    decoded = decode(raw) if raw.lstrip().startswith("CUSTOM_FORM,") else None
    if decoded is None:
        return None
    parts = [decoded.roles.get("subject", ""), decoded.narrative]
    if decoded.roles.get("incident_status", "").casefold() == "resolved":
        parts.append("(SitRep status: situation resolved.)")
    return "\n".join(part for part in parts if part).strip()
