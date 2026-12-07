"""National Weather Service alerts relayed as APRS bulletins, one county a line:

    KM4ACK: BLN4: "Flash Flood Warning:Bedford till 2026-12-06T1945"
    KM4ACK: BLN2: "Flood Watch:Bedford,TN till 2026-12-07T0000"

The line names the product, the county (with its state, or without it) and when it ends.
Such a bulletin is placed in its county, titled by its hazard there ("Flooding in Bedford
County, TN") and, while the county's alerts keep coming, joins one event per county and
hazard however often the end time is updated. A county named without its state is looked
for in the states the same station's other alerts name (KM4ACK relays Middle Tennessee:
"Bedford" is Bedford County, TN, not Bedford County, VA).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

_PRODUCT = r"[A-Z][A-Za-z/ ]*?(?:Warning|Watch|Advisory|Statement|Emergency|Alert)"
_RELAY = re.compile(rf'"?\s*(?P<product>{_PRODUCT})\s*:\s*(?P<area>[A-Za-z .,\'-]+?)\s+till\s+(?P<until>[\dT:-]+)\s*"?\s*$')

# A hazard's name in a title: "Flooding in Coffee County, TN".
NOUNS = {"flood": "Flooding", "tornado": "Tornado threat", "thunderstorm": "Severe storms", "winter": "Winter weather",
         "fog": "Dense fog", "heat": "Extreme heat", "wind": "High wind", "fire": "Fire danger",
         "tropical": "Tropical storm", "coastal": "Coastal hazard", "air": "Poor air quality",
         "avalanche": "Avalanche danger"}
# The order a product's hazard is read in: "Flash Flood Warning" is flooding, "Tornado Watch" a tornado.
_ORDER = ("tornado", "flood", "tropical", "thunderstorm", "winter", "heat", "fire", "wind", "fog", "coastal", "air",
          "avalanche")

# Each station's alerts that name their state: the states it relays.
_STATES: dict[str, Counter] = {}


@dataclass(frozen=True)
class Relay:
    product: str          # "Flash Flood Warning"
    county: dict | None   # the county's entry (name, kind, state, lat, lon), or None if unsure
    named: str            # the area as written ("Bedford")
    until: str            # "2026-12-06T1945"
    hazard: str           # "flood"

    @property
    def place(self) -> str:
        """ "Bedford County, TN" (or the name as written, when the county isn't known)."""
        county = self.county
        return f"{county['name']} {county['kind']}, {county['state']}" if county else self.named

    @property
    def title(self) -> str:
        return f"{NOUNS.get(self.hazard, self.product)} in {self.place}"

    @property
    def incident(self) -> str:
        """One event per county and hazard ("nws:flood:47003")."""
        return f"nws:{self.hazard}:{self.county['fips']}" if self.county else ""


def _sender(message) -> str:
    return (message.fields.get("sender") or message.fields.get("station") or "").upper()


def _line(message) -> re.Match | None:
    if message.source_application != "APRS" or message.fields.get("type") != "BULLETIN":
        return None
    from s2_watch.adapters.aprs_is import POSITION_TEXT

    text = POSITION_TEXT.sub("", message.raw_content)
    body = text.split(": ", 2)[-1] if text.count(": ") >= 2 else text   # "KM4ACK: BLN4: ..."
    return _RELAY.match(body.strip())


def learn(message) -> None:
    """Note the state a station's alert names ("Flood Watch:Bedford,TN"), for its alerts that don't."""
    match = _line(message)
    if match is None:
        return
    state = _state_of(match.group("area"))[1]
    if state:
        _STATES.setdefault(_sender(message), Counter())[state] += 1


def learn_from(store) -> None:
    """Learn the states each station's saved alerts name (at start, before any is placed)."""
    for message in store.messages_containing("APRS", " till "):
        learn(message)


def _state_of(area: str) -> tuple[str, str]:
    """ "Bedford,TN" -> ("Bedford", "TN"); "Bedford" -> ("Bedford", "")."""
    from s2_watch.locating import load_gazetteer

    name, _comma, last = area.rpartition(",")
    state = last.strip().upper()
    if name and state in load_gazetteer().state_names:
        return name.strip(), state
    return area.strip(), ""


def _county(name: str, state: str, sender: str) -> dict | None:
    from s2_watch.locating import load_gazetteer, normalize

    entries = [entry for entry in load_gazetteer().counties.get(normalize(re.sub(r"(?i)\s+county$", "", name)), ())
               if entry["kind"].casefold() != "city"]
    if state:
        entries = [entry for entry in entries if entry["state"] == state]
    elif len(entries) > 1:
        known = _STATES.get(sender, Counter())
        entries = [entry for entry in entries if entry["state"] in known] or entries
        if len(entries) > 1 and known:     # the state the station names most
            best = max(known[entry["state"]] for entry in entries)
            entries = [entry for entry in entries if known[entry["state"]] == best]
    return entries[0] if len(entries) == 1 else None


def relay(message) -> Relay | None:
    """The alert a relayed NWS bulletin carries, or None for any other message."""
    match = _line(message)
    if match is None:
        return None
    from s2_watch.corroboration import hazards

    learn(message)
    product = " ".join(match.group("product").split())
    found = hazards(product)
    hazard = next((family for family in _ORDER if family in found), "")
    name, state = _state_of(match.group("area"))
    return Relay(product, _county(name, state, _sender(message)), name, match.group("until"), hazard)
