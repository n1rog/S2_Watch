"""Decide where a message is about, using the most specific location it names.

Levels, most specific first; the first level that yields a location wins and every
location found at that level is returned:

    precise  latitude/longitude pairs and 6-character grid squares
    city     cities and towns
    county   counties, parishes and boroughs
    grid     4-character grid squares
    state    states (names, "City, ST", MR06OK-style suffixes)
    region   MARS regions (MR01-MR10)

Broader levels also narrow the narrower ones: a state or MARS region named in the
same message decides which "Springfield" or "Washington County" is meant, and a
geocoded town outside the named region is rejected. For StatReps, which report on
the sender's own area, the sender's grid square counts at its grid level.

Matching is case-insensitive because much radio traffic is all capitals, so place
names are looked up in bundled gazetteers rather than spotted by capitalisation.
"""

import json
import math
import re
import unicodedata
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from s2_watch.geo import (
    extract_coordinates,
    extract_mars_region_references,
    grids_in_text,
    maidenhead_to_coordinates,
)
from s2_watch.dedup import strip_envelope
from s2_watch.geocoding import GeocodingError
from s2_watch.outages import utility_place
from s2_watch.towns import find_town
from s2_watch.models import Message

DATA_DIR = Path(__file__).resolve().parent / "data"
LEVELS = ("precise", "city", "county", "grid", "state", "region")
# Levels shown under the map's "General locations" filter rather than "News locations".
GENERAL_LEVELS = {"state", "region", "country"}

_WORD = r"[A-Z][A-Z.'-]*"
_LOCATIVE = re.compile(
    r"\b(?:IN|NEAR|AT|AROUND|OUTSIDE(?:\s+OF)?|FROM|OF|TO|ACROSS|THROUGH|DOWNTOWN)\s+"
    rf"({_WORD}(?:\s+{_WORD}){{0,2}})"
)
_COUNTY = re.compile(rf"\b({_WORD}(?:\s+{_WORD}){{0,2}})\s+(?:COUNTY|CNTY|CO\.|PARISH|BOROUGH)(?![A-Z])")
_COUNTY_SUFFIX = re.compile(r"\s(?:COUNTY|CNTY|CO\.?|PARISH|BOROUGH)$")
# Status lines usually open with the state: "MO - FLOOD WATCH", "AZ: Dust engulfs ...".
_WORD_CODES = {"IN", "OR", "ME", "OK", "HI", "OH"}     # state codes that are also everyday words
_STATE_PREFIX = re.compile(r"^\s*([A-Z]{2})(?:\s*/\s*[A-Z]{2})*\s*[-–—:]")
# In StatReps and CommStat status lines (",EM12JV,1,X23,+,TX USUAL RIG") the state
# opens the text even without punctuation.
_STATE_WORD_PREFIX = re.compile(r"^\s*([A-Z]{2})\s+[A-Z]")
# A state's code on its own, in a headline: "84,000 without power in MD", "across VA", "NJ storm
# aftermath". Codes that are common words or other things ("IN", "OR", "ME", "OK", "LA" for Los
# Angeles, "MS", "CO." for county...) never count this way.
_LOOSE_CODES = ("AK AZ AR CA CT DC FL GA IA IL KS KY MA MD MI MN MO NC ND NH NJ NM NV NY PA RI SC SD TN TX UT VA "
                "VT WA WI WV WY").split()
_LOOSE_STATE = re.compile(r"\b(?:IN|ACROSS|THROUGHOUT|AROUND|ALL\s+OVER|(?:NORTHERN|SOUTHERN|EASTERN|WESTERN|CENTRAL)"
                          r"|PARTS\s+OF)\s+(" + "|".join(_LOOSE_CODES) + r")\b(?!['-]|\s*&)")
# The Associated Press's abbreviations, with their dot: "across eastern Pa.", "in N.J.", "Calif.".
AP_STATES = {"ALA": "AL", "ARIZ": "AZ", "ARK": "AR", "CALIF": "CA", "COLO": "CO", "CONN": "CT", "DEL": "DE",
             "FLA": "FL", "GA": "GA", "ILL": "IL", "IND": "IN", "KAN": "KS", "KY": "KY", "LA": "LA", "MD": "MD",
             "MASS": "MA", "MICH": "MI", "MINN": "MN", "MISS": "MS", "MO": "MO", "MONT": "MT", "NEB": "NE",
             "NEV": "NV", "N.H": "NH", "N.J": "NJ", "N.M": "NM", "N.Y": "NY", "N.C": "NC", "N.D": "ND",
             "OKLA": "OK", "ORE": "OR", "PA": "PA", "R.I": "RI", "S.C": "SC", "S.D": "SD", "TENN": "TN",
             "VT": "VT", "VA": "VA", "WASH": "WA", "W.VA": "WV", "WIS": "WI", "WYO": "WY"}
_AP_STATE = re.compile(r"\b(?:IN|ACROSS|THROUGHOUT|AROUND|ALL\s+OVER|(?:NORTHERN|SOUTHERN|EASTERN|WESTERN|CENTRAL)"
                       r"|PARTS\s+OF)\s+(" + "|".join(re.escape(code) for code in sorted(AP_STATES, key=len, reverse=True))
                       + r")\.(?!\w)")
# At a headline's start, not codes that often begin one as something else ("PA system", "VA hospital",
# "MD Anderson", "CT scan", "MA degree").
_LEADING_STATE = re.compile(r"^\s*(" + "|".join(code for code in _LOOSE_CODES if code not in {"PA", "VA", "MD", "CT", "MA", "DC"})
                            + r")\s+(?=[A-Z]{3})")
_STATUS_LINE = re.compile(r",[A-R]{2}[0-9]{2}(?:[A-X]{2})?,\d+,[A-Z0-9]{3},", re.IGNORECASE)
# Words that continue a longer (often Spanish) place name after a US town's name.
_NAME_CONTINUATIONS = {"DEL", "DE", "LA", "LAS", "LOS", "EL", "DA", "DO", "DI"}
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_PREPOSITIONS = re.compile(r"\b(?:IN|NEAR|AT|AROUND|OUTSIDE|OF|FROM|TO|ACROSS|THROUGH|AND)\b")
# Washington, DC, however it is written, becomes "WASHINGTON, DC". A bare "DC" counts only
# where it is plainly a place ("IN DC", "NORTHWEST DC", "DC POLICE"), not "12V DC".
DC_ANCHOR = (38.9072, -77.0369)
_DC_DOTS = re.compile(r"\bD\.\s?C\.?(?![A-Z])")
_DC_NAMES = re.compile(
    r"\bWASHINGTON,?\s+DC\b|\bDISTRICT\s+OF\s+COLUMBIA\b"
    r"|\bWASHINGTON\s+(?:MONUMENT|NAVY\s+YARD)\b|\bGEORGE\s+WASHINGTON\s+UNIVERSITY\b"
    # Neighbourhoods no other U.S. city has.
    r"|\b(?:FOGGY\s+BOTTOM|DUPONT\s+CIRCLE|ADAMS\s+MORGAN|ANACOSTIA|LOGAN\s+CIRCLE|TENLEYTOWN|"
    r"CONGRESS\s+HEIGHTS|NATIONAL\s+MALL)\b"
    r"|\b(?:(IN|NEAR|ACROSS|AROUND|OUTSIDE|THROUGHOUT)\s+)?(?:DOWNTOWN|UPTOWN|NORTHWEST|NORTHEAST|SOUTHWEST|SOUTHEAST|"
    r"NW|NE|SW|SE)\s+DC\b"
    r"|\b(IN|NEAR|ACROSS|AROUND|OUTSIDE|THROUGHOUT)\s+DC\b"
    r"|\bDC(?=\s+(?:AREA|REGION|METRO|POLICE|FIRE|MAYOR|COUNCIL|RESIDENTS|NEIGHBORHOODS?|STREETS?|HOMES|CUSTOMERS)\b)"
)
# "WASHINGTON" alone is the state, but not in these names.
_NOT_THE_STATE = {"WASHINGTON": r"(?<!GEORGE\s)WASHINGTON(?!\s+(?:MONUMENT|NATIONALS|COMMANDERS|WIZARDS|CAPITALS|"
                                r"MYSTICS|POST|DULLES|UNIVERSITY|HOSPITAL|MEMORIAL|NAVY\s+YARD|BOULEVARD|BLVD|"
                                r"AVENUE|AVE|STREET|SQUARE|HEIGHTS|BRIDGE|CIRCLE)\b)"}
# A news story's web address often names its place: ".../power-outages-hit-h-street-northwest-dc".
_SLUG_JUNK = re.compile(r"\.(?:s?html?|php|aspx?)$|\b\d+\b|_")


def dc_named(upper: str) -> str:
    """The text with each way of naming Washington, DC written "WASHINGTON, DC"."""
    upper = _DC_DOTS.sub("DC", upper)
    # Each becomes a phrase of its own, "IN WASHINGTON, DC", so the words before it ("H STREET
    # NORTHWEST DC") aren't read as part of the city's name.
    return _DC_NAMES.sub(lambda match: f" {match.group(1) or match.group(2) or 'IN'} WASHINGTON, DC", upper)


def url_place_words(url: str) -> str:
    """The words of a story's address after the site name, for finding its place."""
    path = re.sub(r"^(?:https?://)?[^/]+", "", url or "").split("?")[0]
    return " ".join(_SLUG_JUNK.sub(" ", path.replace("-", " ").replace("/", " ")).split())


def written_as_name(phrase: str, text: str) -> bool:
    """Whether a phrase is written as a name in the text: in text that isn't all capitals,
    "in shooting" isn't a place but "in Etna" may be. In all capitals (radio) anything may be."""
    letters = [c for c in text if c.isalpha()]
    if not letters or sum(c.isupper() for c in letters) > 0.8 * len(letters):
        return True
    words = phrase.split()
    if not words:
        return False
    pattern = r"\b" + r"\W+".join(re.escape(word) for word in words) + r"\b"
    return any(all(word[:1].isupper() for word in match.group(0).split())
               for match in re.finditer(pattern, text, re.IGNORECASE))


def _named_abroad(name: str) -> bool:
    """Whether a town's name is also a country or major city abroad (Paris, Athens, London)."""
    from s2_watch.world import load_world

    found = load_world().find(f"IN {name.upper()}")      # "in": some country names count only after it
    return found is not None and (found[4] or {}).get("code") not in ("US", "USA")


@dataclass(frozen=True)
class ResolvedLocation:
    level: str
    lat: float
    lon: float
    label: str
    state: str | None = None     # two-letter abbreviation, when known
    region: int | None = None    # MARS region 1-10, when known

    @property
    def kind(self) -> str:
        return "region" if self.level in GENERAL_LEVELS else "news"


def normalize(name: str) -> str:
    text = unicodedata.normalize("NFKD", name.replace("’", "'")).encode("ascii", "ignore").decode().upper()
    text = re.sub(r"(?<=[A-Z])'S\b", "", text)     # "SPAIN'S" -> "SPAIN"
    text = re.sub(r"\bSAINT\b", "ST", text)
    text = re.sub(r"\bSAINTE\b", "STE", text)
    text = re.sub(r"[.'`]", "", text)
    return " ".join(text.replace("-", " ").split())


@dataclass
class Gazetteer:
    state_names: dict[str, str]                      # "OK" -> "Oklahoma"
    state_by_name: dict[str, str]                    # "OKLAHOMA" -> "OK"
    state_region: dict[str, int]                     # "OK" -> 6
    state_anchor: dict[str, tuple[float, float]]
    region_anchor: dict[int, tuple[float, float]]
    region_shapes: dict[int, list[list[list[tuple[float, float]]]]]
    counties: dict[str, list[dict]]                  # normalized name -> entries
    places: dict[str, list[dict]]                    # normalized name -> entries
    _point_cache: dict = field(default_factory=dict)

    def in_region(self, region: int, lat: float, lon: float) -> bool:
        return any(_point_in_polygon(lat, lon, polygon) for polygon in self.region_shapes.get(region, []))

    def locate_point(self, lat: float, lon: float) -> tuple[str | None, int | None]:
        """State (nearest county centre, if close) and MARS region of a coordinate."""
        key = (round(lat, 2), round(lon, 2))
        if key not in self._point_cache:
            nearest = min(
                (county for entries in self.counties.values() for county in entries),
                key=lambda county: (county["lat"] - lat) ** 2 + (county["lon"] - lon) ** 2,
            )
            close = (nearest["lat"] - lat) ** 2 + (nearest["lon"] - lon) ** 2 <= 1.5 ** 2
            state = nearest["state"] if close else None
            region = self.state_region.get(state) if state else None
            if region is None:
                region = next((r for r in self.region_shapes if self.in_region(r, lat, lon)), None)
            self._point_cache[key] = (state, region)
        return self._point_cache[key]

    def county_at(self, lat: float, lon: float) -> str | None:
        """FIPS code of the county containing the point (from the bundled county outlines)."""
        key = ("county", round(lat, 3), round(lon, 3))
        if key not in self._point_cache:
            self._point_cache[key] = next(
                (fips for fips, (south, west, north, east), polygons in _county_shapes()
                 if south <= lat <= north and west <= lon <= east
                 and any(_point_in_polygon(lat, lon, polygon) for polygon in polygons)),
                None,
            )
        return self._point_cache[key]

    def with_area(self, location: "ResolvedLocation") -> "ResolvedLocation":
        """Fill in a location's state and region where the level did not already give them."""
        if location.state or location.region:
            region = location.region or self.state_region.get(location.state or "")
            return ResolvedLocation(location.level, location.lat, location.lon, location.label,
                                    location.state, region)
        state, region = self.locate_point(location.lat, location.lon)
        return ResolvedLocation(location.level, location.lat, location.lon, location.label, state, region)


def _point_in_polygon(lat: float, lon: float, rings: list[list[tuple[float, float]]]) -> bool:
    inside = False
    for ring in rings:  # even-odd rule also handles holes
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
                inside = not inside
    return inside


@lru_cache(maxsize=1)
def _county_shapes() -> list[tuple[str, tuple[float, float, float, float], list]]:
    """(FIPS, bounding box, polygons) for every county, read once from the map's county file."""
    text = (DATA_DIR / "web" / "counties.js").read_text(encoding="utf-8")
    collection = json.loads(text[text.index("=") + 1:].rstrip().rstrip(";"))
    shapes = []
    for feature in collection["features"]:
        geometry = feature["geometry"]
        polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
        rings = [[[tuple(point) for point in ring] for ring in polygon] for polygon in polygons]
        lons = [point[0] for polygon in rings for point in polygon[0]]
        lats = [point[1] for polygon in rings for point in polygon[0]]
        shapes.append((feature["properties"]["fips"], (min(lats), min(lons), max(lats), max(lons)), rings))
    return shapes


@lru_cache(maxsize=1)
def _counties_by_fips() -> dict[str, dict]:
    return {county["fips"]: county for county in json.loads((DATA_DIR / "us_counties.json").read_text(encoding="utf-8"))}


def county_by_fips(fips: str) -> dict | None:
    """A county's entry (name, kind, state, lat, lon) from its five-digit FIPS code."""
    return _counties_by_fips().get(fips)


_SENDER_COUNTY = re.compile(r"^(?:([A-Z]{2})(?=[A-Z][a-z]))?\s*(?:City\s*and\s*)?([A-Z][A-Za-z.' ]*?)\s*(County|Parish|Borough)")


def sender_county(sender: str, state: str | None = None) -> dict | None:
    """The county an alerting authority is named after: "AZCoconinoCountyDepartmentofEmergency
    Management" and "Tulsa County Sheriff's Office" -> their county's entry; None if unsure."""
    match = _SENDER_COUNTY.search(sender.strip())
    if not match:
        return None
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", match.group(2))     # "SantaCruz" -> "Santa Cruz"
    state = match.group(1) or state
    entries = [county for county in _counties_by_fips().values()
               if normalize(county["name"]) == normalize(name) and county["kind"].casefold() == match.group(3).casefold()
               and (not state or county["state"] == state)]
    return entries[0] if len(entries) == 1 else None


NEAR_TOWN_KM = 15


def describe_point(lat: float, lon: float) -> str:
    """A point as a reader would name it: the bundled town within NEAR_TOWN_KM ("Tulsa, OK"),
    else its county ("Coconino County, AZ"), else ""."""
    gazetteer = load_gazetteer()
    scale = math.cos(math.radians(lat))
    towns = [entry for entries in gazetteer.places.values() for entry in entries]
    if towns:
        town = min(towns, key=lambda e: (e["lat"] - lat) ** 2 + ((e["lon"] - lon) * scale) ** 2)
        if math.hypot(town["lat"] - lat, (town["lon"] - lon) * scale) * 111.2 <= NEAR_TOWN_KM:
            return f"{town['name']}, {town['state']}"
    county = county_by_fips(gazetteer.county_at(lat, lon) or "")
    return f"{county['name']} {county['kind']}, {county['state']}" if county else ""


@lru_cache(maxsize=1)
def load_gazetteer() -> Gazetteer:
    regions = json.loads((DATA_DIR / "mars_regions.geojson").read_text(encoding="utf-8"))
    state_names, state_region, state_anchor, region_anchor, region_shapes = {}, {}, {}, {}, {}
    for feature in regions["features"]:
        props = feature["properties"]
        region = int(props["region"])
        region_anchor[region] = tuple(props["anchor"])
        for abbreviation, state in props.get("states", {}).items():
            state_names[abbreviation] = state["name"]
            state_region[abbreviation] = region
            state_anchor[abbreviation] = tuple(state["anchor"])
        geometry = feature["geometry"]
        polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
        region_shapes[region] = [[[tuple(point) for point in ring] for ring in polygon] for polygon in polygons]
    if "DC" not in state_names:    # the MARS region data lists states only
        state_names["DC"] = "District of Columbia"
        state_region["DC"] = next((region for region, shapes in region_shapes.items()
                                   if any(_point_in_polygon(*DC_ANCHOR, polygon) for polygon in shapes)), 3)
        state_anchor["DC"] = DC_ANCHOR
    state_by_name = {name.upper(): abbreviation for abbreviation, name in state_names.items()}

    counties: dict[str, list[dict]] = {}
    for county in json.loads((DATA_DIR / "us_counties.json").read_text(encoding="utf-8")):
        counties.setdefault(normalize(county["name"]), []).append(county)
    places: dict[str, list[dict]] = {}
    for place in json.loads((DATA_DIR / "places.json").read_text(encoding="utf-8")):
        state = state_by_name.get(place["admin1"].upper())
        if place["country"] == "USA" and state:
            if state == "DC":    # listed as "Washington, D.C."; found as "WASHINGTON, DC"
                place = {**place, "name": "Washington"}
            places.setdefault(normalize(place["name"]), []).append({**place, "state": state})
    return Gazetteer(state_names, state_by_name, state_region, state_anchor, region_anchor,
                     region_shapes, counties, places)


def _state_names_pattern(gazetteer: Gazetteer) -> re.Pattern:
    names = sorted((_NOT_THE_STATE.get(name, re.escape(name)) for name in gazetteer.state_by_name),
                   key=len, reverse=True)
    # "Washington County" and "New York City" are not the states.
    return re.compile(r"\b(" + "|".join(names) + r")\b(?!\s+(?:COUNTY|CO\.|PARISH|CITY)\b)(?!,?\s*DC\b)")


# A headline's trailing outlet name: "French protests kick off | The Peninsula Qatar".
_OUTLET = re.compile(r"\s+([|\-–—])\s+([^|\-–—]{2,60})$")


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def without_outlet(message: Message) -> Message:
    """A news headline without the outlet's name after it (it names a newspaper, not where the
    news is): after "|" always; after a dash when it matches the sender's site."""
    if str(message.fields.get("type", "")).upper() != "NEWS":
        return message
    match = _OUTLET.search(message.raw_content)
    if match is None:
        return message
    outlet = _compact(match.group(2))
    site = _compact(re.sub(r"^(?:https?://)?(?:www\.)?", "", str(message.fields.get("sender", ""))).rsplit(".", 1)[0])
    same = bool(outlet and site) and (outlet in site or site in outlet
                                      or outlet.removeprefix("the") in site or site.removeprefix("the") in outlet)
    if match.group(1) != "|" and not same:
        return message
    return replace(message, raw_content=message.raw_content[:match.start()])


class LocationResolver:
    def __init__(self, geocoder=None) -> None:
        self.geocoder = geocoder
        self.gazetteer = load_gazetteer()
        # The operator's corrections, checked first: (phrase pattern or message hash, location).
        self._corrections: list[tuple[re.Pattern | str, ResolvedLocation]] = []
        self._state_pattern = _state_names_pattern(self.gazetteer)
        abbreviations = "|".join(self.gazetteer.state_names)
        names = "|".join(sorted((re.escape(n) for n in self.gazetteer.state_by_name), key=len, reverse=True))
        # One pattern for every bundled town name; names shared with a state ("NEW YORK")
        # need the "City, ST" form and are left out.
        town_names = sorted(
            (re.escape(name) for name in self.gazetteer.places if name not in self.gazetteer.state_by_name),
            key=len, reverse=True,
        )
        self._town_pattern = re.compile(r"\b(" + "|".join(town_names) + r")\b")
        self._city_state = re.compile(
            rf"\b({_WORD}(?:\s+{_WORD}){{0,3}}),\s*(?:({abbreviations})|({names}))\b"
        )

    def set_corrections(self, corrections: list[tuple[str, ResolvedLocation]]) -> None:
        """Where the operator said places really are: a phrase ("BIXBY") wherever a message
        uses it, or one message ("#msg:<hash>", see message_hash)."""
        compiled: list[tuple[re.Pattern | str, ResolvedLocation]] = []
        for phrase, location in corrections:
            if phrase.startswith("#msg:"):
                compiled.append((phrase, location))
            elif normalize(phrase):
                compiled.append((re.compile(r"\b" + re.escape(normalize(phrase)) + r"\b"), location))
        self._corrections = compiled

    def resolve(self, message: Message) -> list[ResolvedLocation]:
        if self._corrections:     # corrections know the message as received, outlet and all
            corrected = self._corrected(message)
            if corrected is not None:
                return [corrected]
        if message.fields.get("type") == "BULLETIN":
            from s2_watch.nws_relay import relay

            alert = relay(message)      # "Flash Flood Warning:Bedford till ...": that county
            if alert is not None and alert.county is not None:
                county = alert.county
                return [self.gazetteer.with_area(ResolvedLocation("county", county["lat"], county["lon"], alert.place,
                                                                  county["state"]))]
        if message.fields.get("type") == "BULLETIN" and message.fields.get("lat"):
            return self._bulletin(message)
        if message.fields.get("type") == "IPAWS ALERT":
            return self._alert_area(message)
        headline = without_outlet(message)
        if headline is not message:
            # The headline's own places first; a local outlet's ("– NBC Chicago") only when it names none.
            found = self._resolve(headline) or self._resolve(message)
        else:
            found = self._resolve(message)
        if not found and message.fields.get("type") == "NEWS" and message.fields.get("url") \
                and "news.google.com" not in message.fields["url"]:   # Google's links are coded, not words
            # Last, the story's address: "/power-outages-hit-foggy-bottom-h-street-northwest-dc".
            found = self._resolve(replace(message, raw_content=url_place_words(message.fields["url"])))
        return found

    def _bulletin(self, message: Message) -> list[ResolvedLocation]:
        """An APRS bulletin: the places its text names; else where its station is (the position
        added to it, which says where the sender is, not where the news is)."""
        from s2_watch.adapters.aprs_is import POSITION_TEXT

        text = POSITION_TEXT.sub("", message.raw_content)
        found = self._resolve(replace(message, raw_content=text))
        if found:
            return found
        try:
            lat, lon = float(message.fields["lat"]), float(message.fields["lon"])
        except (KeyError, ValueError):
            return []
        station = message.fields.get("station") or message.fields.get("sender", "")
        return [self._abroad(self.gazetteer.with_area(ResolvedLocation("precise", lat, lon, f"Station {station}")))]

    def _alert_area(self, message: Message) -> list[ResolvedLocation]:
        """A public alert names the area it covers: placed at the middle of its outline, labelled
        with its own name for the area and its county ("Sedona 8-9-10, Coconino County, AZ")."""
        fields = message.fields
        try:
            lat, lon = float(fields["lat"]), float(fields["lon"])
        except (KeyError, ValueError):
            return self._alert_by_sender(message)
        county = f"{fields['county']}, {fields.get('state', '')}".strip(", ") if fields.get("county") else ""
        label = ", ".join(part for part in (fields.get("area", ""), county or describe_point(lat, lon)) if part)
        return [self._abroad(self.gazetteer.with_area(
            ResolvedLocation("precise", lat, lon, label or f"Coordinates {lat:.3f}, {lon:.3f}",
                             fields.get("state") or None)))]

    def _alert_by_sender(self, message: Message) -> list[ResolvedLocation]:
        """An alert saved without its outline: the place its text names, else the county that sent it
        ("AZCoconinoCountyDepartmentofEmergencyManagement"), labelled with the alert's area name (the
        text after its last dash, "Sedona 8-9-10")."""
        parts = [part.strip() for part in message.raw_content.split(" — ")]
        area = message.fields.get("area") or (parts[-1] if len(parts) > 1 and len(parts[-1]) <= 80 else "")
        found = self._resolve(message)
        if found and found[0].level not in GENERAL_LEVELS:
            return found
        county = sender_county(message.fields.get("sender", ""), found[0].state if found else None)
        if county is None:
            return found
        label = ", ".join(part for part in (area, f"{county['name']} {county['kind']}, {county['state']}") if part)
        return [self.gazetteer.with_area(ResolvedLocation("county", county["lat"], county["lon"], label, county["state"]))]

    def _resolve(self, message: Message) -> list[ResolvedLocation]:
        fields = {key.casefold(): str(value) for key, value in message.fields.items()}
        # Numbers and words inside links are not locations.
        text = _URL.sub(" ", message.raw_content)
        upper = dc_named(normalize_text(text))
        context = self._context(upper, text, fields)
        for level in LEVELS:
            found = getattr(self, f"_{level}")(upper, text, fields, context, message)
            if found:
                return [self._abroad(self.gazetteer.with_area(location)) for location in dict.fromkeys(found)]
        return self._world(text)

    def _abroad(self, location: ResolvedLocation) -> ResolvedLocation:
        """Coordinates or a grid square outside the U.S. carry their country's name (at sea, the
        nearest coast's)."""
        if location.state or location.region or location.level not in ("precise", "grid"):
            return location
        from s2_watch.world import load_world

        country = load_world().nearest_country(location.lat, location.lon)
        return replace(location, state=country["name"]) if country else location

    def _world(self, text: str) -> list[ResolvedLocation]:
        """Last: a country or major city abroad the message names (s2_watch.world)."""
        from s2_watch.world import load_world

        found = load_world().find(text)
        if found is None:
            return []
        kind, name, lat, lon, country = found
        country_name = country["name"] if country else ""
        label = f"{name}, {country_name}" if kind == "city" and country_name else name
        return [ResolvedLocation("city" if kind == "city" else "country", lat, lon, label, country_name or None)]

    def _corrected(self, message: Message) -> ResolvedLocation | None:
        own = f"#msg:{message_hash(message)}"
        plain = None
        for key, location in self._corrections:
            if isinstance(key, str):
                if key == own:
                    return location
                continue
            if plain is None:
                plain = normalize(normalize_text(_URL.sub(" ", message.raw_content)))
            if key.search(plain):
                return location
        return None

    # -- context: states and regions named anywhere in the message ---------------------

    def _context(self, upper: str, text: str, fields: dict[str, str]) -> dict:
        g = self.gazetteer
        states: list[str] = []
        city_state_pairs: list[tuple[str, str]] = []
        # A code that is also a word counts only as written in capitals: "strikes, or a shortage" isn't Oregon.
        word_codes = {code for code in _WORD_CODES if re.search(rf"\b{code}\b", text)} if text != text.upper() \
            else set(_WORD_CODES)
        for match in self._city_state.finditer(upper):
            state = match.group(2) or g.state_by_name.get(match.group(3) or "", "")
            if match.group(2) in _WORD_CODES and match.group(2) not in word_codes:
                continue
            if state:
                # "FLOODING IN TULSA, OK" -> "TULSA"
                city = _PREPOSITIONS.split(match.group(1))[-1].strip()
                if city and not _COUNTY_SUFFIX.search(city):  # "TULSA COUNTY, OK" is a county
                    city_state_pairs.append((city, state))
                states.append(state)
        for match in self._state_pattern.finditer(upper):
            states.append(g.state_by_name[match.group(1)])
        # Before ASCII normalisation, which would drop the em dash in "MN — ...".
        body = strip_envelope(text).upper()
        prefix = _STATE_PREFIX.match(body)
        status_line = "STATREP" in fields.get("type", "").upper() or _STATUS_LINE.search(text)
        if not prefix and status_line:
            prefix = _STATE_WORD_PREFIX.match(body)
        if prefix and prefix.group(1) in g.state_names:
            states.append(prefix.group(1))
        if fields.get("type", "").upper() == "NEWS":
            states.extend(match.group(1) for match in _LOOSE_STATE.finditer(upper))
            states.extend(AP_STATES[match.group(1)] for match in _AP_STATE.finditer(upper))
            leading = _LEADING_STATE.match(upper)
            if leading:
                states.append(leading.group(1))
        field_state = fields.get("state", "").strip().upper()
        if field_state in g.state_names:
            states.append(field_state)
        elif field_state in g.state_by_name:
            states.append(g.state_by_name[field_state])
        # A power company that serves one state says where a story is that names no state ("PECO").
        utility = utility_place(upper)
        if utility and not states:
            states.append(utility[0])
        references = extract_mars_region_references(text, fields)
        suffix_states = [state for region, state in references
                         if state and g.state_region.get(state) == region]
        regions = list(dict.fromkeys(region for region, _state in references))
        return {
            "states": list(dict.fromkeys(states)),
            "suffix_states": list(dict.fromkeys(suffix_states)),
            "regions": regions,
            "references": references,
            "city_state_pairs": city_state_pairs,
            "utility": utility,
        }

    def _allowed(self, context: dict, state: str) -> bool:
        states = context["states"] + context["suffix_states"]
        if states:
            return state in states
        if context["regions"]:
            return self.gazetteer.state_region.get(state) in context["regions"]
        return True

    def _constrained(self, context: dict) -> bool:
        return bool(context["states"] or context["suffix_states"] or context["regions"])

    # -- levels ------------------------------------------------------------------------

    def _precise(self, upper, text, fields, context, message):
        found = [ResolvedLocation("precise", lat, lon, "Coordinates in report")
                 for lat, lon in extract_coordinates(text)]
        for grid in grids_in_text(text):
            if len(grid) == 6:
                lat, lon = maidenhead_to_coordinates(grid)
                found.append(ResolvedLocation("precise", lat, lon, f"Grid {grid.upper()}"))
        return self._with_statrep_grid(found, fields, 6)

    def _grid(self, upper, text, fields, context, message):
        found = []
        for grid in grids_in_text(text):
            if len(grid) == 4:
                lat, lon = maidenhead_to_coordinates(grid)
                found.append(ResolvedLocation("grid", lat, lon, f"Grid {grid.upper()}"))
        return self._with_statrep_grid(found, fields, 4)

    def _with_statrep_grid(self, found, fields, length):
        """The form's grid in place of the same grid read from its text (named once)."""
        form = self._statrep_grid(fields, length)
        points = {(location.lat, location.lon) for location in form}
        return [location for location in found if (location.lat, location.lon) not in points] + form

    def _statrep_grid(self, fields, length):
        # A FLMSG SitRep, SpotRep or StatRep gives the grid "of reported location".
        form = fields.get("report", "") in ("SITREP", "SPOTREP", "STATREP") and fields.get("report_grid")
        if "STATREP" not in fields.get("type", "").upper() and not form:
            return []
        grid = ((fields.get("report_grid") if form else "") or fields.get("grid") or fields.get("gridsquare") or "").strip()
        coordinates = maidenhead_to_coordinates(grid) if len(grid) == length else None
        if not coordinates:
            return []
        kind = {"SITREP": "SitRep", "SPOTREP": "SpotRep"}.get(fields.get("report", ""), "StatRep") if form else "StatRep"
        return [ResolvedLocation("precise" if length == 6 else "grid", *coordinates,
                                 f"{kind} area, grid {grid[:4].upper()}{grid[4:].lower()}")]

    def _city(self, upper, text, fields, context, message):
        g = self.gazetteer
        # "TULSA COUNTY" names the county, not the city.
        upper = _COUNTY.sub(" ", upper)
        # Strong candidates: explicit "City, ST", location fields, "in/near X" phrases.
        strong: list[tuple[str, str | None]] = [(city, state) for city, state in context["city_state_pairs"]]
        for key in ("city", "location", "place", "town"):
            if fields.get(key, "").strip():
                strong.append((normalize_text(fields[key]), None))
        for match in _LOCATIVE.finditer(upper):
            phrase = _PREPOSITIONS.split(match.group(1))[0].strip()
            if phrase:
                strong.append((phrase, None))

        # One candidate per name, keeping the one that names its state.
        by_name: dict[str, tuple[str, str | None]] = {}
        for phrase, state in strong:
            key = normalize(phrase)
            if key and (key not in by_name or (state and not by_name[key][1])):
                by_name[key] = (phrase, state)
        found: list[ResolvedLocation] = []
        unresolved: list[tuple[str, str | None]] = []
        for phrase, state in by_name.values():
            place = self._lookup_place(phrase, state, context, require_unique=state is None)
            if place:
                found.append(self._place_location(place))
            elif phrase.strip():
                unresolved.append((phrase, state))
        # Bare names: large cities anywhere, or any listed town inside a named state/region.
        plain = normalize(upper)
        for match in self._town_pattern.finditer(plain):
            name = match.group(1)
            following = plain[match.end():].split()
            if following and following[0] in _NAME_CONTINUATIONS:
                continue
            # "ENID OK": a town followed by its own state's code, with no comma.
            own_state = [e for e in g.places[name] if following and following[0] == e["state"]]
            if len(own_state) == 1:
                found.append(self._place_location(own_state[0]))
                continue
            candidates = [e for e in g.places[name] if self._allowed(context, e["state"])]
            if len(candidates) == 1 and (self._constrained(context) or candidates[0]["rank"] <= 3):
                found.append(self._place_location(candidates[0]))
        if not found:
            # A smaller town a headline names without its state ("shooting in East Providence").
            town = find_town(text, lambda state: self._allowed(context, state),
                             context["states"] + context["suffix_states"], _named_abroad)
            if town:
                name, state, lat, lon = town
                return [ResolvedLocation("city", lat, lon, f"{name}, {state}", state)]
        if not found and self.geocoder:
            found.extend(self._geocode([(phrase, state) for phrase, state in unresolved if written_as_name(phrase, text)],
                                       context))
        return found

    def _lookup_place(self, phrase: str, state: str | None, context: dict, require_unique: bool):
        words = normalize(phrase).split()
        # Longest leading match first: "PORT ARTHUR TX" before "PORT".
        for length in range(len(words), 0, -1):
            name = " ".join(words[:length])
            entries = self.gazetteer.places.get(name)
            if not entries or (name in self.gazetteer.state_by_name and not state):
                continue
            if length < len(words) and words[length] in _NAME_CONTINUATIONS:
                return None  # "San Jose del Palmar" is not San Jose
            if state:
                entries = [e for e in entries if e["state"] == state]
            else:
                entries = [e for e in entries if self._allowed(context, e["state"])]
            if len(entries) == 1 or (entries and not require_unique):
                return max(entries, key=lambda e: e["population"])
            return None
        return None

    def _place_location(self, place: dict) -> ResolvedLocation:
        return ResolvedLocation("city", place["lat"], place["lon"], f"{place['name']}, {place['state']}",
                                place["state"])

    def _geocode(self, candidates, context) -> list[ResolvedLocation]:
        g = self.gazetteer
        found = []
        for phrase, state in candidates:
            name = phrase.title()
            states = [state] if state else (context["states"] + context["suffix_states"])[:1]
            query = f"{name}, {g.state_names[states[0]]}, USA" if states else f"{name}, USA"
            try:
                coordinates = self.geocoder.geocode(query)
            except GeocodingError:
                continue
            if not coordinates:
                continue
            if context["regions"] and not any(g.in_region(r, *coordinates) for r in context["regions"]):
                continue  # e.g. a same-named town outside the region the message is addressed to
            label = f"{name}, {states[0]}" if states else name
            found.append(ResolvedLocation("city", coordinates[0], coordinates[1], label))
        return found

    def _county(self, upper, text, fields, context, message):
        phrases = [match.group(1) for match in _COUNTY.finditer(upper)]
        if fields.get("county", "").strip():
            phrases.append(normalize_text(re.sub(r"(?i)\s+(county|parish|borough)$", "", fields["county"].strip())))
        found = []
        for phrase in phrases:
            words = normalize(phrase).split()
            # Longest trailing name first: "FLOODING IN ST LOUIS" -> "ST LOUIS".
            for start in range(len(words)):
                entries = self.gazetteer.counties.get(" ".join(words[start:]))
                if not entries:
                    continue
                entries = [e for e in entries if self._allowed(context, e["state"])]
                counties = [e for e in entries if e["kind"].casefold() != "city"] or entries
                if len(counties) == 1:
                    county = counties[0]
                    found.append(ResolvedLocation(
                        "county", county["lat"], county["lon"],
                        f"{county['name']} {county['kind']}, {county['state']}", county["state"],
                    ))
                break
        utility = context.get("utility")
        if not found and utility and utility[1] and self._allowed(context, utility[0]):
            # Nothing nearer named: the middle of the utility's area ("PECO area (Philadelphia, PA)").
            found.append(ResolvedLocation("county", *utility[1], utility[2], utility[0]))
        return found

    def _state(self, upper, text, fields, context, message):
        g = self.gazetteer
        return [
            ResolvedLocation("state", *g.state_anchor[state], f"{g.state_names[state]}", state)
            for state in dict.fromkeys(context["states"] + context["suffix_states"])
            if state in g.state_anchor
        ]

    def _region(self, upper, text, fields, context, message):
        g = self.gazetteer
        return [
            ResolvedLocation("region", *g.region_anchor[region], f"MARS Region {region} (MR{region:02d})",
                             None, region)
            for region in context["regions"] if region in g.region_anchor
        ]


def message_hash(message: Message) -> str:
    """Identifies one message's text, for a correction that applies to it alone."""
    import hashlib

    return hashlib.sha1(f"{message.source_application}\x1f{message.raw_content}".encode("utf-8")).hexdigest()[:16]


def normalize_text(text: str) -> str:
    # Curly quotes would otherwise vanish: "DC’s" must not become "DCS".
    text = text.replace("’", "'").replace("‘", "'")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().upper()
