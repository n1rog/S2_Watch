"""A SitRep, SpotRep or StatRep says what its sender judged: the category, the precedence, the
incident's status, the source and how far it is trusted, and (a StatRep) the conditions. Those
take the place of what keywords or the local AI guessed from its words.

    precedence   Flash, Immediate or Priority: high urgency
    status       Resolved: low urgency (and the event may close: "situation resolved")
    category     the form's category, or a MAGNET StatRep's event type
    conditions   a StatRep (FLMSG or Commstat) with any Red: high; any Yellow: medium
    trust        the report's confidence (Trusted / High 0.9 ... Questionable / Low 0.3)

A SitRep or SpotRep is always news: a station filed an incident report. A digest sent on a
SitRep form (a weekly bulletin) is left to its items' own words.
"""

from __future__ import annotations

import json
from dataclasses import replace

from s2_watch.analysis.base import AnalysisResult
from s2_watch.analysis.categories import NEWS_CATEGORIES
from s2_watch.flmsg_forms import FILED_REPORTS, condition_colour
from s2_watch.models import Message

URGENT_PRECEDENCE = ("flash", "immediate", "priority")
# A MAGNET StatRep's event type.
EVENT_TYPES = {
    "severe weather": "Climate / Environment", "flooding": "Climate / Environment",
    "wildfire": "Climate / Environment", "earthquake": "Climate / Environment",
    "winter storm": "Climate / Environment", "hurricane": "Climate / Environment",
    "infrastructure failure": "Infrastructure", "power outage": "Infrastructure",
    "communications outage": "Infrastructure", "civil unrest": "Civil Unrest",
    "security": "Crime", "medical": "Health / Wellness", "public health": "Health / Wellness",
}
TRUST = {"high": 0.9, "medium": 0.7, "low": 0.5}
RANK = {"low": 1, "medium": 2, "high": 3}
# Commstat's StatRep conditions, in its order (the 12 columns, or the 12 digits JS8Call sends),
# and its codes.
COMMSTAT_CONDITIONS = ("Map", "Power", "Water", "Medical", "Comms", "Travel", "Internet", "Fuel", "Food",
                       "Crime", "Civil", "Political")
COMMSTAT_CODES = {"1": "Green", "2": "Yellow", "3": "Red", "4": "Unknown"}


def commstat_conditions(codes) -> str:
    """A Commstat StatRep's conditions as the ``conditions`` field (JSON), "" when none were sent."""
    pairs = [[label, COMMSTAT_CODES[str(code).strip()]] for label, code in zip(COMMSTAT_CONDITIONS, codes)
             if str(code or "").strip() in COMMSTAT_CODES]
    return json.dumps(pairs) if pairs else ""


def statrep(message: Message) -> bool:
    """A station status report from any source: FLMSG's StatRep forms, Commstat's StatReps."""
    return message.fields.get("report") == "STATREP" or "STATREP" in message.fields.get("type", "").upper()


def filed_report(message: Message) -> str:
    """SITREP, SPOTREP or STATREP for a FLMSG report form (not a digest's item); "" otherwise."""
    kind = message.fields.get("report", "")
    return kind if kind in FILED_REPORTS and not message.fields.get("digest") else ""


def conditions(message: Message) -> list[tuple[str, str, str]]:
    """A StatRep's conditions: (label, as sent, Green/Yellow/Red/Unknown)."""
    try:
        pairs = json.loads(message.fields.get("conditions") or "[]")
    except ValueError:
        return []
    return [(label, value, condition_colour(value) or "Unknown") for label, value in pairs]


def trust_confidence(trust: str) -> float | None:
    """Confidence from the sender's "Source Trust / Confidence" (Questionable sources less)."""
    if not trust:
        return None
    parts = [part.strip().casefold() for part in trust.split("/")]
    level = TRUST.get(parts[-1]) if len(parts) > 1 else None
    if parts[0].startswith("trust"):
        return level or 0.8
    if parts[0].startswith("question"):
        return (level or 0.5) - 0.2
    return level - 0.1 if level else None


def apply_form(message: Message, result: AnalysisResult | None) -> AnalysisResult | None:
    """``result`` with the sender's own judgement from the form in place of the guesses."""
    kind = filed_report(message)
    if not kind and statrep(message) and message.fields.get("conditions"):
        kind = "STATREP"                     # a Commstat StatRep: its conditions only
    if not kind:
        return result
    fields = message.fields
    if result is None:
        from s2_watch.analysis.ollama import readable_text

        result = AnalysisResult(False, "routine", "low", " ".join(readable_text(message).split())[:300], 0.5)
    base = result
    category, urgency, newsworthy = base.category, base.urgency, base.newsworthy
    reasons = []
    stated = fields.get("form_category", "")
    stated = stated if stated in NEWS_CATEGORIES else EVENT_TYPES.get(stated.casefold(), "")
    if kind in ("SITREP", "SPOTREP"):
        newsworthy = True
        if stated:
            category = stated
        elif category == "routine":
            category = "Military Conflict" if kind == "SPOTREP" else "Infrastructure"
        urgency = urgency if base.newsworthy else "medium"
    else:
        # A StatRep is news when something isn't Green. All Green says nothing either way: a QST
        # sent as a StatRep (K9DGY's) is judged by its words.
        colours = {colour for _label, _value, colour in conditions(message)}
        if "Red" in colours or "Yellow" in colours:
            newsworthy = True
            raised = "high" if "Red" in colours else "medium"
            urgency = raised if RANK[raised] > RANK.get(urgency, 0) or not base.newsworthy else urgency
            category = stated or (category if base.newsworthy else "Infrastructure")
            reasons.append("StatRep " + ("Red" if "Red" in colours else "Yellow"))
        elif stated and base.newsworthy:
            category = stated
    precedence = fields.get("precedence", "").casefold()
    if any(word in precedence for word in URGENT_PRECEDENCE):
        urgency = "high"
        reasons.append(fields["precedence"])
    status = fields.get("incident_status", "").casefold()
    if status == "resolved":
        urgency = "low"
        reasons.append("Resolved")
    confidence = trust_confidence(fields.get("trust", ""))
    if confidence is None and not base.newsworthy and newsworthy:
        confidence = 0.6                     # a filed report the keywords didn't recognise
    named = (kind.title().replace("rep", "Rep"),) if filed_report(message) else ()
    terms = tuple(dict.fromkeys((*base.matched_terms, *named, *reasons)))
    return replace(base, newsworthy=newsworthy, category=category if newsworthy else base.category,
                   urgency=urgency, confidence=base.confidence if confidence is None else confidence,
                   matched_terms=terms)
