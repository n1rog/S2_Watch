import hashlib
import json
import re
from dataclasses import dataclass
from functools import cached_property

from s2_watch.analysis.base import AnalysisResult, NewsAnalyzer
from s2_watch.analysis.category_patterns import CATEGORY_PATTERNS, ENVIRONMENTAL_HAZARDS_PATTERN
from s2_watch.models import Message
from s2_watch.outages import not_news


@dataclass(frozen=True)
class Rule:
    """Terms match at the start of a word ("flood" matches "flooding", "riot" not "patriot").

    Patterns are regular expressions for phrasing that plain terms cannot cover.
    """

    category: str
    terms: tuple[str, ...]
    urgency: str = "medium"
    patterns: tuple[str, ...] = ()

    @cached_property
    def _compiled(self) -> tuple[re.Pattern, ...]:
        return tuple(
            [re.compile(r"\b" + re.escape(term.casefold())) for term in self.terms]
            + [re.compile(pattern, re.IGNORECASE) for pattern in self.patterns]
        )

    def matches(self, content: str, skip: frozenset[str] = frozenset()) -> list[str]:
        """The first match of each term or pattern, passing over words in ``skip`` (the
        operator stopped using them)."""
        found = []
        for pattern in self._compiled:
            for match in pattern.finditer(content):
                word = match.group(0).casefold()
                if word not in skip:
                    found.append(word)
                    break
        return found


# Sports stories use violent words for play: "prolific shooting performance", "shot 52%",
# "an explosive offense", "Wildcats attack the basket". In one, those words don't count unless
# the story also says real violence happened ("shooting at a basketball game", police, a victim).
_SPORTS = re.compile(
    r"\b(?:basketball|football|baseball|softball|soccer|hockey|volleyball|lacrosse|wrestling|tennis|golf|"
    r"athletics|ncaa|nba|wnba|nfl|nhl|mlb|mls|playoffs?|postseason|season\s+opener|tournament|championship|"
    r"halftime|overtime|quarterback|touchdowns?|rebounds?|assists?|three[-\s]pointers?|3[-\s]pointers?|"
    r"free\s+throws?|field\s+goals?|home\s+runs?|innings?|goalkeeper|scor(?:ed|ing)\s+\d+\s+points|"
    r"\d+\s+points|(?:win|victory|loss|defeat)\s+(?:over|against|to)|"
    r"\d{1,3}-\d{1,3}\s+(?:win|victory|loss|defeat|rout)|(?:beat|beats|tops|edges|routs|falls?\s+to)\s+\w+|"
    r"\d{1,3}-\d{1,3}(?!\s*(?:inch|mph|ft|feet|foot|miles?|degrees|percent|%|acres|people|hours|days)))\b",
    re.IGNORECASE)
_SPORTS_ANYWHERE = re.compile(r"(?=(" + _SPORTS.pattern + r"))", re.IGNORECASE)
_PLAY_WORDS = re.compile(r"^(?:shoot|shot|gun|fire|attack|blast|bomb|explos|kill|battle|strike|assault|ambush|"
                         r"hostage|massacre|slaughter|war)", re.IGNORECASE)
_REAL_VIOLENCE = re.compile(
    r"\b(?:police|sheriff|deputies|officers?|suspects?|victims?|wounded|injur\w*|gunman|gunmen|gunfire|gunshots?|"
    r"hospital\w*|arrest\w*|charged|homicide|fatal\w*|deadly|died|dead|deaths?|killed|slain|murder\w*|stabb\w*|"
    r"manhunt|lockdown|evacuat\w*|plead\w*|pleads?|guilty|plea|charges?|jail\w*|prison|sentenc\w*|court|"
    r"indict\w*|trial)\b",
    re.IGNORECASE)


_SPORTS_OUTLET = re.compile(r"athletic|sports|espn|\b(?:nba|wnba|nfl|nhl|mlb|ncaa|maxpreps)\b|bleacher|rivals\.com|"
                            r"247sports|si\.com", re.IGNORECASE)


def sports_play(text: str, outlet: str = "") -> bool:
    """A sports story with no sign of real violence: its violent words are about play. Two
    sports signs in the text, or a sports outlet (a university's athletics site, ESPN)."""
    if _REAL_VIOLENCE.search(text):
        return False
    if outlet and _SPORTS_OUTLET.search(outlet):
        return True
    signs = {match.group(1).casefold() for match in _SPORTS_ANYWHERE.finditer(text)}   # overlapping
    return len(signs) >= 2


# Heat, cold and winter weather; readings alone ("20F GUD HERE") are not news.
# Civil unrest. "Demonstration" alone is left out: it is mostly "for demonstration purposes".
SEVERE_UNREST_PATTERNS = (
    r"\briot(?:s|ing|ers?)?\b", r"\bloot(?:ing|ers?|ed)\b", r"\bcurfews?\b", r"\bcivil\s+(?:unrest|disorder)\b",
    r"\b(?:tear\s*gas(?:sed)?|rubber\s+bullets?|pepper\s*spray(?:ed)?|flash\s*bangs?|less[-\s]lethal)\b",
    r"\b(?:unlawful\s+assembl(?:y|ies)|dispersal\s+orders?)\b", r"\binsurrection(?:s|ists?)?\b",
    r"\bnational\s+guard\s+(?:deployed|deploying|activated|called\s+(?:in|up|out)|mobiliz\w+|troops)\b",
)
UNREST_PATTERNS = (
    r"\b(?:counter[-\s]?|anti[-\s]?)?protest(?:s|ers?|ors?|ing|ed)?\b", r"\bdemonstrat(?:ions|ors?)\b",
    r"\bunrest\b", r"\bcivil\s+(?:disturbances?|tensions?)\b", r"\bmarchers\b",
    r"\brall(?:y|ies)\b(?!\s+points?)", r"\bno\s+kings\b", r"\b(?:angry|violent|hostile|unruly)\s+crowds?\b",
    r"\bblocking\s+(?:roads?|streets?|highways?|traffic|intersections?|freeways?)\b",
)

SEVERE_WEATHER_PATTERNS = (
    r"\b(?:excessive|extreme|dangerous)\s+heat\b",
    r"\bheat\s*(?:warnings?|emergenc(?:y|ies))\b",
    r"\b(?:bitter(?:ly)?|extreme|dangerous)\s+cold\b",
    r"\bwind\s*chill\s+warnings?\b",
    r"\b(?:blizzards?|ice\s*storms?|derechos?|tropical\s+storms?)\b",
)
# Radiological and nuclear incidents. "Radiation" and "nuclear" alone are left out: solar
# radiation, radiation therapy and nuclear policy are not incidents.
RADIOLOGICAL_PATTERNS = (
    r"\bradiolog\w*\s+(?:releases?|leaks?|incidents?|accidents?|emergenc(?:y|ies)|events?|hazards?|"
    r"contamination|exposures?|materials?|sources?|dispersal|alerts?)\b",
    r"\bradiation\s+(?:releases?|leaks?|exposures?|emergenc(?:y|ies)|alarms?|sickness|poisoning|spikes?|"
    r"hazards?|warnings?)\b",
    r"\bradioactiv\w*", r"\bdirty\s+bombs?\b", r"\b(?:melt\s*downs?|criticality\s+(?:accidents?|events?))\b",
    r"\bnuclear\s+(?:incidents?|accidents?|releases?|leaks?|emergenc(?:y|ies)|disasters?|power\s+plant\s+warnings?)\b",
    r"\b(?:radiological|radioactive|nuclear)\s+contamination\b", r"\bcontamination\s+beyond\b",
)
# Outage wording the topic vocabulary misses: "1,176 customers lost power", "manhole fire".
INFRASTRUCTURE_PATTERNS = (
    r"\b(?:lost|lose|loses|losing)\s+power\b", r"\bknock(?:s|ed|ing)?\s+out\s+(?:the\s+)?power\b",
    r"\bpower\s+(?:was\s+)?knocked\s+out\b", r"\bmanholes?\s+(?:fires?|explosions?|smok\w*)\b",
    r"\bsmoke\s+from\s+(?:a\s+)?manholes?\b", r"\bsinkholes?\b", r"\bgas\s+explosions?\b",
    r"\bbridge\s+collapses?\b",
)
WEATHER_PATTERNS = (
    r"\b(?:high|intense|oppressive)\s+heat\b",
    r"\bheat\s*(?:advisor(?:y|ies)|index|indices|waves?|domes?|exhaustion|strokes?|illness(?:es)?)\b",
    r"\brecord\s+(?:high|low|heat|cold)s?\b", r"\btriple[-\s]digits?\b",
    r"\bsevere\s+cold\b",
    r"\bcold\s+(?:waves?|snaps?|advisor(?:y|ies)|warnings?|weather\s+advisor(?:y|ies))\b",
    r"\bwind\s*chills?\b", r"\b(?:hard\s+)?freeze\s+(?:warnings?|watch(?:es)?)\b", r"\bhard\s+freeze\b",
    r"\bfrost\s+advisor(?:y|ies)\b", r"\b(?:sub|below)[-\s]?(?:freezing|zero)\b",
    r"\barctic\s+(?:blast|air|outbreak)\b", r"\bpolar\s+vortex\b", r"\bhypotherm", r"\bfrostbite\b",
    r"\bwinter\s+(?:storms?|weather\s+advisor(?:y|ies))\b", r"\bsnow\s*(?:fall|storms?|squalls?|emergenc(?:y|ies))\b",
    r"(?<![!#\w.])\d+(?:-\d+)?\s*(?:\"|in(?:ch(?:es)?)?\.?)\s+(?:of\s+)?snow\b",
    r"\b(?:icy\s+(?:roads?|conditions|streets?|highways?)|black\s+ice|freezing\s+rain|sleet)\b",
    r"\b(?:thunder\s*storms?|hail(?:storms?)?|lightning|severe\s+weather|high\s+winds?|damaging\s+winds?)\b",
    r"\b(?:red\s+flag\s+warnings?|droughts?|dense\s+fog|heavy\s+rain|dust\s*storms?)\b",
)


# Cyber news (0.66.2): an attack or break-in is Infrastructure news, an authority's warning or
# a cryptography advisory low-urgency news (a crime pattern may name ransomware Crime first).
# Once matched, the model can't call it routine
# (HybridNewsAnalyzer): llama3.2 passed over "JERA ... confirmed unauthorized access".
CYBER_ATTACK_PATTERNS = (
    r"\bcyber[-\s]?(?:attacks?|incidents?|intrusions?|breach(?:es)?|espionage)\b", r"\bransomware\b",
    r"\bunauthori[sz]ed\s+access\b", r"\b(?:network|systems?|security|data)\s+(?:intrusions?|breach(?:es)?)\b",
    r"\bhack(?:ed|ers?|ing\s+(?:campaign|group))\b", r"\b(?:ddos|denial[-\s]of[-\s]service)\b",
    r"\bmalware\b", r"\bzero[-\s]?day\s+(?:exploits?|vulnerabilit\w+|flaws?|attacks?)\b",
)
CYBER_ADVISORY_PATTERNS = (
    r"^\s*qst\s+cyber", r"\bcyber(?:security)?\s*(?:advisor(?:y|ies)|warnings?|alerts?|watch)\b",
    r"\bpost[-\s]quantum\b", r"\bcryptograph(?:y|ic)\b(?=[^.]{0,80}\b(?:break|warn\w*|threats?|migrat\w*|vulnerab\w*))",
    r"\b(?:cisa|nsa|ncsc|fbi)\b(?=[^.]{0,80}\b(?:urg\w*|warn\w*|advis\w*|directive)\b)",
)
CYBER_RULES = (
    Rule("Infrastructure", (), "medium", CYBER_ATTACK_PATTERNS),
    Rule("Infrastructure", (), "low", CYBER_ADVISORY_PATTERNS),
)
_CYBER = re.compile("|".join(CYBER_ATTACK_PATTERNS + CYBER_ADVISORY_PATTERNS), re.IGNORECASE | re.MULTILINE)


def cyber_news(text: str) -> bool:
    """Whether a message is cyber news by its wording (an attack, a breach, an advisory)."""
    return bool(_CYBER.search(text))


# Wording of the official and open feeds added in 0.29 (public alerts, space weather,
# airports, volcanoes, cyber, borders) that the category patterns don't cover.
FEED_RULES = (
    Rule("Climate / Environment", (), "high", (
        r"\bevacuation\s+(?:immediate|orders?)\b", r"\bshelter[-\s]+in[-\s]+place\b",
        r"\b(?:debris\s+flow|mudslides?|landslides?|storm\s+surge|tsunamis?)\b", r"\bhazardous\s+materials?\s+warning\b",
        r"\bvolcano:.*\b(?:watch|warning)\b", r"\beruptions?\b", r"\btropical\s+cyclones?\b")),
    Rule("Crime", (), "high", (
        r"\blaw\s+enforcement\s+warning\b", r"\bchild\s+abduction\s+emergency\b", r"\bamber\s+alert\b",
        r"\bblue\s+alert\b", r"\bmissing\s+(?:and\s+)?endangered\b", r"\bsilver\s+alert\b", r"\bcivil\s+danger\s+warning\b")),
    Rule("Infrastructure", (), "high", (
        r"\b911\s+(?:telephone\s+)?outage\b", r"\bnoaa\s+scale\s+(?:g[45]|r[345]|s[345])\b",
        # A nationwide stoppage of air traffic, not one airport's weather stop.
        r"\b(?:nationwide|national|countrywide)\s+ground\s+stops?\b",
        r"\bground\s+stops?\b[^.]{0,60}\b(?:nationwide|all\s+(?:u\.?s\.?\s+)?(?:flights|airports|departures)|"
        r"across\s+the\s+(?:country|u\.?s\.?|nation))\b",
        r"\b(?:faa|flights?)\b[^.]{0,40}\b(?:grounds?|grounded|halts?|halted)\s+(?:all|every)\s+(?:u\.?s\.?\s+)?flights\b")),
    Rule("Infrastructure", (), "medium", (
        r"\bspace\s+weather\b", r"\bground\s+stop\b", r"\bairport\s+closed\b",
        r"\bknown\s+exploited\s+vulnerability\b", r"\bborder\s+crossing\s+(?:closed|temporarily\s+closed)\b")),
    *CYBER_RULES,
    # Any other public alert an authority sent through IPAWS (road closures, local emergencies).
    Rule("Infrastructure", (), "low", (r"^public\s+alert\s+\(ipaws\)",)),
    # NASA FIRMS heat clusters: often field burns or industry, so low urgency.
    Rule("Climate / Environment", (), "low", (r"^satellite\s+heat\s+detection\b",)),
)


class RuleBasedNewsAnalyzer(NewsAnalyzer):
    """Deterministic, offline classifier intended as a safe baseline."""

    DEFAULT_RULES = (
        Rule("Climate / Environment", ("tornado", "hurricane", "flood", "evacuation", "wildfire", "earthquake"), "high",
             SEVERE_WEATHER_PATTERNS),
        Rule("Climate / Environment", (), "medium", WEATHER_PATTERNS),
        Rule("Climate / Environment", (), "high", RADIOLOGICAL_PATTERNS),
        Rule("Crime", ("missing person", "burglary", "robbery", "arrest", "murder", "shooting", "shots fired",
                       "stabbing", "homicide", "active shooter"), "high"),
        Rule("Infrastructure", ("power outage", "bridge closed", "road closed", "water main", "communications outage"), "medium"),
        Rule("Infrastructure", (), "medium", INFRASTRUCTURE_PATTERNS),
        Rule("Health / Wellness", ("medical emergency", "ambulance", "injured", "outbreak", "hospital"), "high"),
        Rule("Civil Unrest", (), "high", SEVERE_UNREST_PATTERNS),
        Rule("Civil Unrest", (), "medium", UNREST_PATTERNS),
        Rule("Economy", ("bank failure", "market crash", "inflation", "unemployment"), "medium"),
        Rule("Military Conflict", ("military conflict", "airstrike", "invasion", "combat", "ceasefire"), "high"),
        Rule("Politics", ("election", "legislation", "government", "political"), "medium"),
        Rule("Supply Chain", ("shortage", "supply chain", "shipment delay", "port closure"), "medium"),
        Rule("Terrorism", ("terrorist", "terrorism", "bomb threat", "extremist attack"), "high"),
        # OSINT items: FAA security flight restrictions are mostly VIP movements; FEMA
        # declarations are natural hazards unless their incident type says otherwise.
        Rule("Politics", (), "medium", (r"\bsecurity flight restriction\b",)),
        Rule("Climate / Environment", (), "medium", (r"\bFEMA (?:Major Disaster|Emergency|Fire Management) declaration\b",)),
        Rule("Health / Wellness", (), "high", (r"\bincident type (?:Biological|Toxic Substances|Chemical)\b",)),
        Rule("Terrorism", (), "high", (r"\bincident type Terrorist\b",)),
        # The category watch forms' vocabulary: whatever a category form captures is at
        # least medium-urgency news in that category.
        *(Rule(category, (), "medium", (pattern,)) for category, pattern in CATEGORY_PATTERNS.items()
          if category != "Climate / Environment"),
        Rule("Climate / Environment", (), "medium", (ENVIRONMENTAL_HAZARDS_PATTERN,)),
        *FEED_RULES,
    )

    def __init__(self, rules: tuple[Rule, ...] = DEFAULT_RULES,
                 excluded: dict[str, list[str]] | None = None) -> None:
        self.rules = rules
        # Words the operator stopped using, per category (Reports → Keyword Noise).
        self.excluded = {category: frozenset(word.casefold() for word in words)
                         for category, words in (excluded or {}).items()}
        self._keywords: dict[str, list[str]] = {}

    @property
    def name(self) -> str:
        """"rules", or "rules:<fingerprint>" with the operator's added or stopped words: a
        change re-checks messages already analysed (saved results are reused by name)."""
        excluded = {category: sorted(words) for category, words in self.excluded.items() if words}
        keywords = {category: sorted(words) for category, words in self._keywords.items() if words}
        if not excluded and not keywords:
            return "rules"
        signature = json.dumps([keywords, excluded], sort_keys=True)
        return "rules:" + hashlib.sha1(signature.encode("utf-8")).hexdigest()[:10]

    @classmethod
    def with_keywords(cls, keywords: dict[str, list[str]] | None,
                      excluded: dict[str, list[str]] | None = None) -> "RuleBasedNewsAnalyzer":
        """The built-in rules plus the operator's own keywords per category (added from
        Possible Misses), each matching at the start of a word, medium urgency; ``excluded``
        words no longer count for their category."""
        extra = tuple(Rule(category, tuple(words), "medium") for category, words in (keywords or {}).items() if words)
        analyzer = cls(cls.DEFAULT_RULES + extra, excluded)
        analyzer._keywords = {category: list(words) for category, words in (keywords or {}).items()}
        return analyzer

    def flags(self, message: Message) -> bool:
        return self.analyze(message).newsworthy

    def analyze(self, message: Message) -> AnalysisResult:
        structured = " ".join(
            value for key, value in message.fields.items()
            if key in {"type", "severity", "scope", "remarks", "grid", "recipient"}
        )
        words = message.raw_content
        if words.lstrip().startswith("CUSTOM_FORM,"):     # a FLMSG form: its subject and narrative
            from s2_watch.flmsg_forms import form_text

            words = form_text(words) or words
        content = f"{words} {structured}".casefold()
        matches = [
            (rule, term)
            for rule in self.rules
            for term in rule.matches(content, self.excluded.get(rule.category, frozenset()))
        ]
        source = " ".join(message.fields.get(key, "") for key in ("outlet", "sender"))
        if matches and message.source_application == "OSINT" and sports_play(message.raw_content, source):
            matches = [(rule, term) for rule, term in matches if not _PLAY_WORDS.match(term)]
        if matches and message.source_application == "OSINT" and not_news(message.raw_content):
            matches = []      # "…shop these Black Friday generator deals", "Blog: riding out an outage"
        if not matches:
            return AnalysisResult(False, "routine", "low", words, 0.1)
        rule_by_priority = {"high": 3, "medium": 2, "low": 1}
        rule, _ = max(matches, key=lambda item: rule_by_priority[item[0].urgency])
        terms = tuple(dict.fromkeys(term for _, term in matches))
        confidence = min(0.95, 0.55 + 0.1 * len(terms) + (0.1 if message.fields else 0))
        urgency = rule.urgency
        # A largely contained wildfire is no longer urgent (NIFC reports "92% contained").
        contained = re.search(r"(\d{1,3})% contained", message.raw_content)
        if contained and rule.urgency == "high":
            percent = int(contained.group(1))
            urgency = "low" if percent >= 90 else "medium" if percent >= 50 else urgency
        category = rule.category
        if message.fields.get("topic") == "infrastructure" and message.source_application == "OSINT":
            # A failing-infrastructure story: its urgency comes from where it is (s2_watch.infrastructure),
            # and "blackout at a hospital" is Infrastructure news, not Health.
            if any(matched.category == "Infrastructure" for matched, _ in matches):
                category = "Infrastructure"
            urgency = message.fields.get("urgency") if message.fields.get("urgency") in rule_by_priority else urgency
        summary = words
        if message.fields.get("type") == "ALERTS" and message.fields.get("severity"):
            summary = f"MagCommstat alert (severity {message.fields['severity']}): {summary}"
        elif message.fields.get("type") == "STATREP" and message.fields.get("scope"):
            summary = f"StatRep for {message.fields['scope']}: {summary}"
        return AnalysisResult(
            True,
            category,
            urgency,
            summary,
            confidence,
            terms,
        )
