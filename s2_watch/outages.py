"""Power outages: which reports are about one, how many customers are out, whether power is
back, and the utilities whose names say where a story is ("PECO" is the Philadelphia area).

Outage stories are worded every way ("62K remain without power", "Schuylkill County power
outages climb to 9,635", "Oncor reports more than 2,000 without power in south Tyler"), often
with no place but the utility's name. Events group outages with outages (events.belongs), and
the map draws them as lightning bolts sized by the customers out.
"""

from __future__ import annotations

import re
from collections import Counter

POWER_MARK = "outage:power"

_POWER = re.compile(
    r"\bwithout\s+(?:power|electricity)\b|\b(?:lost|lose|loses|losing|lost\s+their)\s+(?:power|electricity)\b"
    r"|\bpower\s+(?:outages?|failures?|cuts?|loss|restored|restoration|is\s+out|was\s+out|out)\b"
    r"|\b(?:electric(?:al|ity)?)\s+(?:outages?|service\s+(?:restored|disrupted))\b"
    r"|\bblackouts?\b|\bknock(?:s|ed|ing)?\s+out\s+(?:the\s+)?(?:power|electricity)\b"
    r"|\bpower\s+(?:was\s+)?knocked\s+out\b|\b(?:customers|homes|households)\s+(?:remain\s+|still\s+)?in\s+the\s+dark\b"
    r"|\brestor(?:e|es|ed|ing)\s+(?:power|electricity)\b",
    re.IGNORECASE)
# "Blackout" that isn't the grid: a TV blackout, a blackout date, a fainting spell.
_NOT_POWER = re.compile(r"\bblackout\s+(?:dates?|period|rules?|restrictions?|curtains?|tattoo|challenge)\b"
                        r"|\b(?:tv|television|media|news|broadcast|streaming)\s+blackouts?\b|\bblacked\s+out\b",
                        re.IGNORECASE)

_SCALE = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "million": 1_000_000}
_WORD_NUMBERS = {"half a million": 500_000, "a quarter of a million": 250_000, "a quarter million": 250_000,
                 "a million": 1_000_000}
_NUMBER = r"(\d{1,3}(?:[,\s]\d{3})+|\d+(?:\.\d+)?)\s*(k|m|thousand|million)?"
_UNITS = (r"(?:(?:customers|homes|households|people|residents|accounts|meters|"
          r"businesses|users)|(?:still\s+|remain\s+|are\s+|were\s+|left\s+)?without\s+(?:power|electricity)"
          r"|(?:power\s+)?outages|lost\s+power|in\s+the\s+dark)")
# A few words may come between ("125,000 St. Louis homes", "2,000 Ameren customers"), but not "of"
# ("90% of power outages") or "in".
_COUNT = re.compile(rf"(?<![\w.$]){_NUMBER}(?!\s*%)\s+(?:(?!(?:of|percent|per|in|mph|km|inches|feet|ft|degrees|years?|days?|hours?|miles)\b)[\w.'&-]+\s+){{0,3}}?{_UNITS}\b",
                    re.IGNORECASE)
# "Outages climb to 9,635"
_COUNT_AFTER = re.compile(rf"\boutages?\s+(?:climb|rise|grow|jump|top|reach|exceed|hit)s?\s+(?:to\s+)?{_NUMBER}\b",
                          re.IGNORECASE)
_STILL = re.compile(r"\b(?:remain(?:s|ed|ing)?|still|left)\b", re.IGNORECASE)

_RESTORED = re.compile(
    r"\b(?:power|electricity|service)\s+(?:has\s+been\s+|have\s+been\s+|was\s+|were\s+|is\s+|now\s+)?"
    r"(?:fully\s+)?restored\b|\brestored\s+(?:power|electricity|service)\b|\bpower\s+(?:is\s+)?back\s+on\b",
    re.IGNORECASE)
_NOT_YET = re.compile(r"\b(?:will|could|may|might|expected|estimate[sd]?|until|before|by\s+\w+day|hopes?\s+to|"
                      r"not|no|yet|when|could\s+take|days?\s+to)\b[^.]{0,40}$", re.IGNORECASE)


def power_outage(text: str) -> bool:
    """A report about a power outage (not a water or internet outage, not a TV blackout)."""
    return bool(_POWER.search(_NOT_POWER.sub(" ", text)))


def _value(number: str, scale: str | None) -> int:
    digits = re.sub(r"[,\s]", "", number)
    try:
        value = float(digits)
    except ValueError:
        return 0
    return int(value * _SCALE.get((scale or "").lower(), 1))


def customers_out(text: str) -> int | None:
    """The number out a report gives ("62K remain without power" -> 62000): the number still out
    when it says so, else the largest; None when it gives none."""
    lowered = " ".join(text.lower().split())
    found: list[tuple[int, bool]] = []
    rest = lowered
    for phrase, value in _WORD_NUMBERS.items():      # longest first: "half a million" isn't "a million"
        match = re.search(rf"\b{phrase}\b", rest)
        if match and re.search(_UNITS, rest[match.end():][:60]):
            found.append((value, False))
            rest = rest[:match.start()] + rest[match.end():]
    for match in _COUNT.finditer(lowered):
        value = _value(match.group(1), match.group(2))
        if 10 <= value <= 50_000_000 and not (re.fullmatch(r"(?:19|20)\d\d", match.group(1)) and not match.group(2)):
            found.append((value, bool(_STILL.search(match.group(0)))))
    for match in _COUNT_AFTER.finditer(lowered):
        value = _value(match.group(1), match.group(2))
        if 10 <= value <= 50_000_000:
            found.append((value, True))
    if not found:
        return None
    still = [value for value, remaining in found if remaining]
    return max(still) if still else max(value for value, _remaining in found)


def power_restored(text: str) -> bool:
    """The report says power is back ("power restored to nearly 2,000"), not that it will be."""
    for match in _RESTORED.finditer(text):
        if not _NOT_YET.search(text[max(0, match.start() - 50):match.start()]):
            return True
    return False


# -- utilities: where a story is when it names only the power company --------------------------

# (pattern, state, (lat, lon) or None, label). Only utilities that serve one state or one area:
# Duke, Xcel, Entergy, FirstEnergy, National Grid and Eversource serve several and say nothing alone.
UTILITIES: tuple[tuple[str, str, tuple[float, float] | None, str], ...] = (
    (r"PECO", "PA", (39.95, -75.17), "PECO area (Philadelphia, PA)"),
    (r"PPL(?:\s+ELECTRIC)?", "PA", (40.60, -75.47), "PPL area (Allentown, PA)"),
    (r"MET-?ED", "PA", (40.34, -75.93), "Met-Ed area (Reading, PA)"),
    (r"PENELEC", "PA", None, "Penelec area, PA"),
    (r"DUQUESNE\s+LIGHT", "PA", (40.44, -80.00), "Duquesne Light area (Pittsburgh, PA)"),
    (r"WEST\s+PENN\s+POWER", "PA", None, "West Penn Power area, PA"),
    (r"JCP\s*&?\s*L|JERSEY\s+CENTRAL\s+POWER", "NJ", None, "JCP&L area, NJ"),
    (r"PSE\s*&\s*G|PSEG(?!\s+LONG\s+ISLAND)", "NJ", (40.74, -74.17), "PSE&G area (Newark, NJ)"),
    (r"ATLANTIC\s+CITY\s+ELECTRIC", "NJ", (39.36, -74.42), "Atlantic City Electric area, NJ"),
    (r"PSEG\s+LONG\s+ISLAND|LIPA", "NY", (40.79, -73.20), "Long Island, NY"),
    (r"CON\s*ED(?:ISON)?|CONSOLIDATED\s+EDISON", "NY", (40.71, -74.01), "Con Edison area (New York City, NY)"),
    (r"ORANGE\s+(?:AND|&)\s+ROCKLAND", "NY", (41.15, -74.05), "Orange & Rockland area, NY"),
    (r"NYSEG", "NY", None, "NYSEG area, NY"),
    (r"RG\s*&\s*E|ROCHESTER\s+GAS\s+(?:AND|&)\s+ELECTRIC", "NY", (43.16, -77.61), "RG&E area (Rochester, NY)"),
    (r"CENTRAL\s+HUDSON", "NY", (41.70, -73.92), "Central Hudson area (Poughkeepsie, NY)"),
    (r"CENTRAL\s+MAINE\s+POWER|CMP", "ME", None, "Central Maine Power area, ME"),
    (r"VERSANT\s+POWER", "ME", (44.80, -68.77), "Versant Power area (Bangor, ME)"),
    (r"GREEN\s+MOUNTAIN\s+POWER", "VT", None, "Green Mountain Power area, VT"),
    (r"PEPCO", "DC", (38.90, -77.04), "Pepco area (Washington, DC)"),
    (r"BGE|BALTIMORE\s+GAS\s+(?:AND|&)\s+ELECTRIC", "MD", (39.29, -76.61), "BGE area (Baltimore, MD)"),
    (r"SMECO", "MD", (38.50, -76.80), "SMECO area (Southern Maryland)"),
    (r"DELMARVA\s+POWER", "DE", None, "Delmarva Power area, DE"),
    (r"DOMINION\s+ENERGY\s+(?:VIRGINIA|VA)", "VA", None, "Dominion Energy area, VA"),
    (r"DOMINION\s+ENERGY\s+(?:SOUTH\s+CAROLINA|SC)", "SC", None, "Dominion Energy area, SC"),
    (r"GEORGIA\s+POWER", "GA", None, "Georgia Power area, GA"),
    (r"ALABAMA\s+POWER", "AL", None, "Alabama Power area, AL"),
    (r"MISSISSIPPI\s+POWER", "MS", None, "Mississippi Power area, MS"),
    (r"FPL|FLORIDA\s+POWER\s+(?:AND|&)\s+LIGHT", "FL", None, "FPL area, FL"),
    (r"TECO|TAMPA\s+ELECTRIC", "FL", (27.95, -82.46), "Tampa Electric area (Tampa, FL)"),
    (r"JEA", "FL", (30.33, -81.66), "JEA area (Jacksonville, FL)"),
    (r"OUC|ORLANDO\s+UTILITIES", "FL", (28.54, -81.38), "OUC area (Orlando, FL)"),
    (r"ENTERGY\s+LOUISIANA", "LA", None, "Entergy Louisiana area, LA"),
    (r"ENTERGY\s+NEW\s+ORLEANS", "LA", (29.95, -90.07), "Entergy New Orleans area (New Orleans, LA)"),
    (r"ENTERGY\s+TEXAS", "TX", None, "Entergy Texas area, TX"),
    (r"ENTERGY\s+ARKANSAS", "AR", None, "Entergy Arkansas area, AR"),
    (r"ENTERGY\s+MISSISSIPPI", "MS", None, "Entergy Mississippi area, MS"),
    (r"CLECO", "LA", None, "Cleco area, LA"),
    (r"CENTERPOINT(?:\s+ENERGY)?", "TX", (29.76, -95.37), "CenterPoint area (Houston, TX)"),
    (r"ONCOR", "TX", None, "Oncor area, TX"),
    (r"AEP\s+TEXAS", "TX", None, "AEP Texas area, TX"),
    (r"AUSTIN\s+ENERGY", "TX", (30.27, -97.74), "Austin Energy area (Austin, TX)"),
    (r"CPS\s+ENERGY", "TX", (29.42, -98.49), "CPS Energy area (San Antonio, TX)"),
    (r"TNMP|TEXAS-NEW\s+MEXICO\s+POWER", "TX", None, "TNMP area, TX"),
    (r"AMEREN\s+MISSOURI", "MO", (38.63, -90.20), "Ameren Missouri area (St. Louis, MO)"),
    (r"AMEREN\s+ILLINOIS", "IL", None, "Ameren Illinois area, IL"),
    (r"OG\s*&\s*E|OKLAHOMA\s+GAS\s+(?:AND|&)\s+ELECTRIC", "OK", (35.47, -97.52), "OG&E area (Oklahoma City, OK)"),
    (r"PSO|PUBLIC\s+SERVICE\s+COMPANY\s+OF\s+OKLAHOMA", "OK", (36.15, -95.99), "PSO area (Tulsa, OK)"),
    (r"COMED|COMMONWEALTH\s+EDISON", "IL", (41.88, -87.63), "ComEd area (Chicago, IL)"),
    (r"DTE(?:\s+ENERGY)?", "MI", (42.33, -83.05), "DTE area (Detroit, MI)"),
    (r"CONSUMERS\s+ENERGY", "MI", None, "Consumers Energy area, MI"),
    (r"WE\s+ENERGIES", "WI", (43.04, -87.91), "We Energies area (Milwaukee, WI)"),
    (r"AEP\s+OHIO", "OH", None, "AEP Ohio area, OH"),
    (r"AES\s+OHIO", "OH", (39.76, -84.19), "AES Ohio area (Dayton, OH)"),
    (r"TOLEDO\s+EDISON", "OH", (41.65, -83.54), "Toledo Edison area (Toledo, OH)"),
    (r"ILLUMINATING\s+COMPANY", "OH", (41.50, -81.69), "Illuminating Company area (Cleveland, OH)"),
    (r"OHIO\s+EDISON", "OH", None, "Ohio Edison area, OH"),
    (r"AES\s+INDIANA", "IN", (39.77, -86.16), "AES Indiana area (Indianapolis, IN)"),
    (r"NIPSCO", "IN", None, "NIPSCO area, IN"),
    (r"LG\s*&\s*E|LOUISVILLE\s+GAS\s+(?:AND|&)\s+ELECTRIC", "KY", (38.25, -85.76), "LG&E area (Louisville, KY)"),
    (r"EPB", "TN", (35.05, -85.31), "EPB area (Chattanooga, TN)"),
    (r"MLGW|MEMPHIS\s+LIGHT", "TN", (35.15, -90.05), "MLGW area (Memphis, TN)"),
    (r"NASHVILLE\s+ELECTRIC", "TN", (36.16, -86.78), "NES area (Nashville, TN)"),
    (r"SANTEE\s+COOPER", "SC", None, "Santee Cooper area, SC"),
    (r"PG\s*&\s*E|PACIFIC\s+GAS\s+(?:AND|&)\s+ELECTRIC", "CA", None, "PG&E area, CA"),
    (r"SOUTHERN\s+CALIFORNIA\s+EDISON|SCE", "CA", None, "Southern California Edison area, CA"),
    (r"SDG\s*&\s*E|SAN\s+DIEGO\s+GAS", "CA", (32.72, -117.16), "SDG&E area (San Diego, CA)"),
    (r"LADWP", "CA", (34.05, -118.24), "LADWP area (Los Angeles, CA)"),
    (r"SMUD", "CA", (38.58, -121.49), "SMUD area (Sacramento, CA)"),
    (r"PUGET\s+SOUND\s+ENERGY", "WA", None, "Puget Sound Energy area, WA"),
    (r"SEATTLE\s+CITY\s+LIGHT", "WA", (47.61, -122.33), "Seattle City Light area (Seattle, WA)"),
    (r"PORTLAND\s+GENERAL\s+ELECTRIC", "OR", (45.52, -122.68), "PGE area (Portland, OR)"),
    (r"ARIZONA\s+PUBLIC\s+SERVICE", "AZ", None, "APS area, AZ"),
    (r"SRP|SALT\s+RIVER\s+PROJECT", "AZ", (33.45, -112.07), "SRP area (Phoenix, AZ)"),
    (r"TUCSON\s+ELECTRIC|TEP", "AZ", (32.22, -110.97), "TEP area (Tucson, AZ)"),
    (r"NV\s+ENERGY", "NV", None, "NV Energy area, NV"),
    (r"IDAHO\s+POWER", "ID", None, "Idaho Power area, ID"),
    (r"HAWAIIAN\s+ELECTRIC|HECO", "HI", None, "Hawaiian Electric area, HI"),
    (r"CHUGACH\s+ELECTRIC", "AK", (61.22, -149.90), "Chugach Electric area (Anchorage, AK)"),
)
# Short names count only in a story about a power outage (utility_place); ones that are
# commonly something else ("APS" schools, "NES", "PGE" for PG&E) are left out.
_UTILITY_PATTERNS = [(re.compile(rf"(?<![A-Z0-9&])(?:{pattern})(?![A-Z0-9])"), state, point, label)
                     for pattern, state, point, label in UTILITIES]


def utility_place(upper: str) -> tuple[str, tuple[float, float] | None, str] | None:
    """(state, point or None, label) of the one utility an upper-case outage story names."""
    if not power_outage(upper):
        return None
    found = []
    for pattern, state, point, label in _UTILITY_PATTERNS:
        match = pattern.search(upper)
        if match:
            found.append((state, point, label))
    states = {state for state, _point, _label in found}
    return found[0] if len(states) == 1 else None


# -- not news: an advertisement or a blog post that mentions outages --------------------------

_ADVERT = re.compile(
    r"\bshop\s+(?:these|the|our|this|now)\b|\b(?:best|top)\s+(?:\d+\s+)?(?:portable\s+)?(?:generators|power\s+stations|"
    r"power\s+banks)\b|\b(?:deals?|sale|discount|coupons?|promo\s+codes?|\d+%\s+off)\b.{0,60}\b(?:generators?|"
    r"power\s+stations?|batter(?:y|ies)|solar\s+generators?)\b|\b(?:generators?|power\s+stations?)\b.{0,60}"
    r"\b(?:deals?|on\s+sale|discounts?|\d+%\s+off)\b",
    re.IGNORECASE)
_BLOG = re.compile(r"^\s*blog\s*[:|\-–—]|[|\-–—]\s*blog\s*$|^\s*(?:sponsored|advertorial|paid\s+content)\b",
                   re.IGNORECASE)


def not_news(text: str) -> bool:
    """An advertisement ("…shop these Black Friday generator deals") or a blog post."""
    return bool(_ADVERT.search(text) or _BLOG.search(text))


# -- naming an outage event ---------------------------------------------------------------------

def outage_title(reports: list[tuple[float | None, float | None, str, str]]) -> tuple[str, tuple[float, float] | None]:
    """An outage event's title from its reports (lat, lon, state, text), named after where most
    of them are, with the most customers out any of them gives; and the point to show it at
    (None: keep the event's own)."""
    from s2_watch.locating import describe_point, load_gazetteer

    points = Counter((round(lat, 2), round(lon, 2)) for lat, lon, _state, _text in reports
                     if lat is not None and lon is not None)
    states = Counter(state for _lat, _lon, state, _text in reports if len(state or "") == 2)
    located = sum(points.values())
    label, point = "", None
    if points:
        (top, count) = points.most_common(1)[0]
        if located == 1 or (count >= 2 and count * 2 >= located):
            label, point = describe_point(*top), top
    if not label and states:
        names = load_gazetteer().state_names
        if len(states) == 1:
            label = names.get(next(iter(states)), next(iter(states)))
        else:
            label = ", ".join(state for state, _count in states.most_common(4)) + ("…" if len(states) > 4 else "")
    if not label and len(reports) > 1:
        label = "no place named"
    counts = [count for count in (customers_out(text) for _lat, _lon, _state, text in reports) if count]
    title = "Power outages" + (f" — {label}" if label else "")
    if counts:
        title += f" · {max(counts):,} without power"
    return title, point
