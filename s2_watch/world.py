"""The world beyond the U.S.: which country and world area a point is in, and the countries
and major cities a message names (data/world.json, built from Natural Earth by
tools/build_world.py).

The operator chooses which world areas S2 Watch covers (Configuration → Coverage); the
United States alone by default. U.S. places always come first: a message is placed abroad
only when it names no U.S. place.
"""

from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path

from s2_watch.locating import _point_in_polygon, normalize

DATA = Path(__file__).resolve().parent / "data" / "world.json"
AREAS = (
    ("us", "United States"),
    ("north_america", "North America (Canada, Mexico, Greenland)"),
    ("central_america", "Central America and the Caribbean"),
    ("south_america", "South America"),
    ("europe", "Europe"),
    ("africa", "Africa"),
    ("asia", "Asia and the Middle East"),
    ("oceania", "Oceania (Australia, Pacific)"),
    ("antarctica", "Antarctica"),
)
AREA_NAMES = dict(AREAS)
SHORT_NAMES = {"us": "United States", "north_america": "North America", "central_america": "Central America",
               "south_america": "South America", "europe": "Europe", "africa": "Africa", "asia": "Asia",
               "oceania": "Oceania", "antarctica": "Antarctica"}
# Country names that are also everyday words, people or U.S. places: they count only after
# "in", "from", "near"... ("strikes in Lebanon", not "Lebanon, PA" or "Chad said").
AMBIGUOUS = {"CHAD", "JORDAN", "TURKEY", "JERSEY", "GUERNSEY", "GEORGIA", "GUINEA", "NIGER", "LEBANON", "PERU",
             "PANAMA", "CHINA", "MALI", "OMAN", "TOGO", "CUBA", "MONTSERRAT", "DOMINICA", "SAMOA", "ARUBA"}
# City names that are also everyday words ("HAIL REPORTED", "MALE SUSPECT", "VAN OVERTURNED",
# "NICE WEATHER"): they count only with their country named ("Nice, France").
AMBIGUOUS_CITIES = {"ARCHANGEL", "BOLOGNA", "COLOGNE", "COLON", "FEZ", "GENT", "HAIL", "HIMS", "HUE", "LIEGE", "MADRAS",
                    "MALE", "NATAL", "NICE", "ORAL", "PERM", "READING", "SARI", "SPLIT", "SPRINGS", "STOKE",
                    "TAMALE", "TOURS", "VAN", "WELLINGTON"}
# Nationality words, for headlines that name no place ("French protests"): they count only
# before a word about a country's affairs, never in "French Quarter" or "Chinese restaurant".
DEMONYMS = {
    "FRENCH": "France", "GERMAN": "Germany", "BRITISH": "United Kingdom", "ISRAELI": "Israel", "IRANIAN": "Iran",
    "RUSSIAN": "Russia", "UKRAINIAN": "Ukraine", "CHINESE": "China", "JAPANESE": "Japan", "MEXICAN": "Mexico",
    "CANADIAN": "Canada", "ITALIAN": "Italy", "SPANISH": "Spain", "TURKISH": "Turkey", "SYRIAN": "Syria",
    "LEBANESE": "Lebanon", "IRAQI": "Iraq", "AFGHAN": "Afghanistan", "PAKISTANI": "Pakistan", "NIGERIAN": "Nigeria",
    "VENEZUELAN": "Venezuela", "COLOMBIAN": "Colombia", "BRAZILIAN": "Brazil", "ARGENTINE": "Argentina",
    "ARGENTINIAN": "Argentina", "CUBAN": "Cuba", "HAITIAN": "Haiti", "NORTH KOREAN": "North Korea",
    "SOUTH KOREAN": "South Korea", "TAIWANESE": "Taiwan", "PALESTINIAN": "Palestine", "SAUDI": "Saudi Arabia",
    "YEMENI": "Yemen", "EGYPTIAN": "Egypt", "SUDANESE": "Sudan", "POLISH": "Poland", "GREEK": "Greece",
    "BELGIAN": "Belgium", "SWEDISH": "Sweden", "NORWEGIAN": "Norway", "FINNISH": "Finland", "DANISH": "Denmark",
    "IRISH": "Ireland", "PORTUGUESE": "Portugal", "SWISS": "Switzerland", "AUSTRIAN": "Austria", "SERBIAN": "Serbia",
    "HUNGARIAN": "Hungary", "ROMANIAN": "Romania", "AUSTRALIAN": "Australia", "FILIPINO": "Philippines",
    "VIETNAMESE": "Vietnam", "THAI": "Thailand", "INDONESIAN": "Indonesia", "ETHIOPIAN": "Ethiopia",
    "SOMALI": "Somalia", "KENYAN": "Kenya", "LIBYAN": "Libya", "JORDANIAN": "Jordan", "QATARI": "Qatar",
    "EMIRATI": "United Arab Emirates", "BELARUSIAN": "Belarus", "ARMENIAN": "Armenia", "AZERBAIJANI": "Azerbaijan",
    "CHILEAN": "Chile", "PERUVIAN": "Peru", "ECUADORIAN": "Ecuador", "BOLIVIAN": "Bolivia", "NICARAGUAN": "Nicaragua",
    "HONDURAN": "Honduras", "GUATEMALAN": "Guatemala", "BANGLADESHI": "Bangladesh", "BURMESE": "Myanmar",
    "ALGERIAN": "Algeria", "MOROCCAN": "Morocco", "TUNISIAN": "Tunisia", "MALIAN": "Mali", "RWANDAN": "Rwanda",
    "UGANDAN": "Uganda", "ZIMBABWEAN": "Zimbabwe", "CZECH": "Czechia", "SLOVAK": "Slovakia", "BULGARIAN": "Bulgaria",
    "CROATIAN": "Croatia", "ALBANIAN": "Albania", "DUTCH": "Netherlands",
}
_AFFAIRS = (r"PROTESTS?|PROTESTERS|DEMONSTRATORS?|DEMONSTRATIONS?|RIOTS?|RIOTERS|UNREST|STRIKES?|STRIKERS|POLICE|"
            r"GOVERNMENT|PRESIDENT|PRIME MINISTER|PM|MINISTER|MINISTRY|PARLIAMENT|LAWMAKERS|ELECTIONS?|VOTERS|"
            r"MILITARY|ARMY|TROOPS|SOLDIERS|FORCES|NAVY|AIR FORCE|AUTHORITIES|OFFICIALS|COURT|CAPITAL|BORDER|COAST GUARD|"
            r"EMBASSY|CITIZENS|NATIONALS|FARMERS|WORKERS|UNIONS?|REBELS|MILITANTS|JUNTA|REGIME|LEADER|CITIES|TOWNS?|"
            r"VILLAGES?|STATE MEDIA|CAPITAL|ENERGY|POWER GRID|POWER PLANTS?|GRID|INFRASTRUCTURE|REGIONS?|OBLASTS?|"
            r"PROVINCES?|TERRITORY|AIRSPACE|SHIPS?|VESSELS?|DRONES?|MISSILES?|BOMBING|SHELLING|ATTACKS?|OFFENSIVE|"
            r"SABOTAGE|CAPTIVITY|PRISONS?|PRISONERS?|SPY|SPIES|SETTLEMENTS|DEATH TOLL")
_DEMONYM = re.compile(r"\b(" + "|".join(sorted(DEMONYMS, key=len, reverse=True)) + r")\s+(?:" + _AFFAIRS + r")\b")

# Spellings people write for cities Natural Earth names differently.
CITY_ALIASES = {"KYIV": "KIEV", "ODESA": "ODESSA", "KHARKOV": "KHARKIV", "YANGON": "RANGOON", "SAIGON": "HO CHI MINH CITY",
                "TEL AVIV": "TEL AVIV-YAFO", "BOMBAY": "MUMBAI", "PEKING": "BEIJING", "CALCUTTA": "KOLKATA",
                "MADRAS": "CHENNAI", "DNIPROPETROVSK": "DNIPRO", "KIEV": "KIEV"}
# A world city this many times bigger than every U.S. place of the same name (London, Paris,
# Moscow) counts without its country named; smaller ones (Athens) need the country.
DWARFS = 30
_LOCATIVE = re.compile(r"\b(?:IN|FROM|OF|NEAR|ACROSS|OVER|INTO|TO|INSIDE|THROUGHOUT|OFF|NORTHERN|SOUTHERN|EASTERN|"
                       r"WESTERN|CENTRAL)\s+$")
NEAREST_KM = 800        # a point at sea belongs to the area of the nearest coast this close

COVERAGE: set[str] = {"us"}


def set_coverage(areas) -> None:
    global COVERAGE
    COVERAGE = {area for area in areas if area in AREA_NAMES} or {"us"}


def covers(area: str | None) -> bool:
    """Whether the operator's coverage includes this area (None: unknown, counted as covered)."""
    return area is None or area in COVERAGE


def describe(areas=None) -> str:
    areas = COVERAGE if areas is None else areas
    return ", ".join(SHORT_NAMES[key] for key, _name in AREAS if key in areas)


def _distance_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


class World:
    def __init__(self, data: dict, us_place_sizes: dict[str, int] | None = None, state_codes=()) -> None:
        self.countries = data["countries"]
        self.by_code = {country["code"]: country for country in self.countries}
        for country in self.countries:
            polygons = [country["shape"]] if country["kind"] == "Polygon" else country["shape"]
            country["rings"] = [[[tuple(point) for point in ring] for ring in polygon] for polygon in polygons]
        names = {}
        for country in self.countries:
            for name in country["names"]:
                key = normalize(name)
                if key and key not in ("UNITED STATES", "UNITED STATES OF AMERICA", "USA"):
                    names.setdefault(key, country)
        self.country_names = names
        self._country_pattern = re.compile(
            r"\b(" + "|".join(sorted((re.escape(n) for n in names), key=len, reverse=True)) + r")\b")
        cities: dict[str, list[dict]] = {}
        for city in data["cities"]:
            cities.setdefault(normalize(city["name"]), []).append(city)
        for alias, name in CITY_ALIASES.items():
            if normalize(name) in cities:
                cities[normalize(alias)] = cities[normalize(name)]
        self.cities = cities
        self.us_place_sizes = us_place_sizes or {}      # U.S. place name -> its largest population
        # "MOSCOW ID", "PARIS TX", "LEBANON PA": a U.S. place, never abroad.
        self._us_state_after = re.compile(r"^\s*,?\s*(?:" + "|".join(sorted(state_codes)) + r")\b") if state_codes else None
        self._city_pattern = re.compile(
            r"\b(" + "|".join(sorted((re.escape(n) for n in cities if len(n) > 2), key=len, reverse=True)) + r")\b")

    def country_at(self, lat: float, lon: float) -> dict | None:
        for country in self.countries:
            west, south, east, north = country["bbox"]
            if west <= lon <= east and south <= lat <= north and any(
                    _point_in_polygon(lat, lon, polygon) for polygon in country["rings"]):
                return country
        return None

    def area_of(self, lat: float, lon: float) -> str | None:
        """The world area of a point; at sea, that of the nearest coast within NEAREST_KM."""
        country = self.nearest_country(lat, lon)
        return country["area"] if country else None

    def nearest_country(self, lat: float, lon: float) -> dict | None:
        """The country a point is in; at sea, the one whose coast is nearest, within NEAREST_KM."""
        country = self.country_at(lat, lon)
        if country is not None:
            return country
        margin = NEAREST_KM / 111 + 1
        best, best_km = None, NEAREST_KM
        for country in self.countries:
            west, south, east, north = country["bbox"]
            if not (west - margin <= lon <= east + margin and south - margin <= lat <= north + margin):
                continue
            for polygon in country["rings"]:
                for ring in polygon:
                    for x, y in ring[::2]:          # every other vertex is close enough at this scale
                        km = _distance_km(lat, lon, y, x)
                        if km < best_km:
                            best, best_km = country, km
        return best

    def find(self, text: str):
        """The most specific place abroad a text names: (kind, name, lat, lon, country), kind
        "city" or "country"; or None."""
        upper = normalize(text)
        named = []
        for match in self._country_pattern.finditer(upper):
            name = match.group(1)
            if name in AMBIGUOUS and not _LOCATIVE.search(upper[max(0, match.start() - 12):match.start()]):
                continue
            if self._us_state_after and self._us_state_after.match(upper[match.end():]):
                continue
            named.append(self.country_names[name])
        named_codes = {country["code"] for country in named}
        for match in self._city_pattern.finditer(upper):
            if self._us_state_after and self._us_state_after.match(upper[match.end():]):
                continue
            options = self.cities[match.group(1)]
            if match.group(1) in AMBIGUOUS_CITIES:
                options = [city for city in options if city["country"] in named_codes]
            # A name a U.S. place also has counts only with its country named, unless the
            # world city dwarfs the U.S. one (London, KY is not who's rioting).
            us_size = self.us_place_sizes.get(match.group(1))
            if us_size is not None:
                options = [city for city in options
                           if city["country"] in named_codes or city["pop"] >= DWARFS * max(us_size, 1)]
            elif named_codes:
                options = [city for city in options if city["country"] in named_codes] or options
            if options:
                city = max(options, key=lambda c: c["pop"])
                country = self.by_code.get(city["country"])
                return "city", city["name"], city["lat"], city["lon"], country
        if named:
            country = named[0]
            return "country", country["name"], country["label"][0], country["label"][1], country
        for match in _DEMONYM.finditer(upper):
            country = self.country_names.get(normalize(DEMONYMS[match.group(1)]))
            if country is not None:
                return "country", country["name"], country["label"][0], country["label"][1], country
        return None


_NATIONALITY = re.compile(r"\b(" + "|".join(sorted(DEMONYMS, key=len, reverse=True)) + r")S?\b")


def mentions_abroad(text: str) -> bool:
    """Whether a text names any country or nationality other than the U.S., however loosely
    ("Russian drone strikes", "thousands of Ukrainians", "northern Peru")."""
    upper = normalize(text)
    world = load_world()
    return bool(_NATIONALITY.search(upper)) or any(
        world.country_names[match.group(1)]["code"] != "USA" for match in world._country_pattern.finditer(upper))


@lru_cache(maxsize=8192)
def area_at(lat: float, lon: float) -> str | None:
    """The world area of a point (remembered: the same places come up again and again)."""
    return load_world().area_of(lat, lon)


def location_area(location) -> str | None:
    """The world area of a resolved location: the U.S. for U.S. states and MARS regions."""
    from s2_watch.locating import load_gazetteer

    if location.region or (location.state and location.state in load_gazetteer().state_names):
        return "us"
    return area_at(location.lat, location.lon)


def everything_covered() -> bool:
    return COVERAGE >= set(AREA_NAMES)


def locations_covered(locations) -> bool:
    """Whether a message is shown under the coverage: it names no place, or a place in a
    covered area. Messages received before an area was taken out of the coverage hide with it."""
    if not locations or everything_covered():
        return True
    return any(covers(location_area(location)) for location in locations)


# U.S. guidance about other countries: shown whatever the coverage.
ALWAYS_COVERED_TYPES = {"TRAVEL ADVISORY"}
# The net's own traffic follows the coverage like news (from 0.66.6; shown everywhere in 0.65.2–0.66.5):
# a QST about Ukraine hides while only the U.S. is covered. The Radio tab still lists all of it.


def always_covered(message) -> bool:
    return message.fields.get("type") in ALWAYS_COVERED_TYPES


def message_covered(message, locations) -> bool:
    """Whether a message is shown under the coverage. An APRS bulletin's station must be in it
    too (a German station's frost warning names no place S2 Watch knows)."""
    if always_covered(message):
        return True
    if message.source_application == "APRS":
        from s2_watch.adapters.aprs_is import station_covered

        if not station_covered(message):
            return False
    return locations_covered(locations)


def place_area(state: str, region=None, point=None) -> str | None:
    """The world area of a saved place (an event's or a report's): its U.S. state or MARS region,
    its point, or the country it names ("Protest — Iran", placed only by the country); None: nowhere."""
    from s2_watch.locating import load_gazetteer

    if region or (state and state in load_gazetteer().state_names):
        return "us"
    if point is not None and point[0] is not None and point[1] is not None:
        return area_at(*point)
    country = load_world().country_names.get(normalize(state)) if state else None
    return country["area"] if country else None


def event_area(event) -> str | None:
    """The world area of an event (an EventSummary): from its state, region or first point."""
    return place_area(event.state, event.region, event.points[0] if event.points else None)


def event_covered(event) -> bool:
    """Whether an event is shown: in the coverage (or placed nowhere), or a State Department
    travel advisory (U.S. guidance about other countries)."""
    return everything_covered() or covers(event_area(event)) or event.title.startswith("Travel advisory")


@lru_cache(maxsize=1)
def load_world() -> World:
    from s2_watch.locating import load_gazetteer

    gazetteer = load_gazetteer()
    sizes = {name: max(place.get("population") or 0 for place in places)
             for name, places in gazetteer.places.items() if any(p["state"] for p in places)}
    for name in gazetteer.counties:
        sizes.setdefault(name, 100_000)     # a county name: treat as a sizeable U.S. place
    return World(json.loads(DATA.read_text(encoding="utf-8")), sizes, set(gazetteer.state_names))
