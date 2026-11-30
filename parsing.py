"""Turn what the user types (or forwards) into a request.

Understands, for example:
    "160", "tr160", "TR 160", "SQ8534"          -> flight number
    "kunming", "KMG", "today i fly to Kunming"  -> destination
    "china"                                      -> country (bot shows city buttons)
    plus "tomorrow" / "tmr" anywhere             -> tomorrow (Singapore time)
"""

import re
from dataclasses import dataclass, field

# (English display name, other names...) -> ICAO codes to search.
# The first name is the city key used in buttons. 3-letter entries are IATA codes.
_CITIES = {
    # Singapore
    ("singapore", "sin"): ["WSSS"],
    # Indonesia
    ("jakarta", "cgk"): ["WIII"],
    ("bali", "denpasar", "dps"): ["WADD"],
    ("surabaya", "sub"): ["WARR"],
    ("medan", "kno"): ["WIMM"],
    ("palembang", "plm"): ["WIPP"],
    ("pekanbaru", "pku"): ["WIBB"],
    ("lombok", "lop"): ["WADL"],
    ("semarang", "srg"): ["WAHS"],
    ("yogyakarta", "jogja", "yia"): ["WAHI"],
    ("balikpapan", "bpn"): ["WALL"],
    ("makassar", "upg"): ["WAAA"],
    ("manado", "mdc"): ["WAMM"],
    ("labuan bajo", "lbj"): ["WATO"],
    ("belitung", "tjq"): ["WIKT"],
    ("pontianak", "pnk"): ["WIOO"],
    # Thailand
    ("bangkok",): ["VTBS", "VTBD"],
    ("bkk",): ["VTBS"],
    ("dmk",): ["VTBD"],
    ("phuket", "hkt"): ["VTSP"],
    ("krabi", "kbv"): ["VTSG"],
    ("chiang mai", "cnx"): ["VTCC"],
    ("chiang rai", "cei"): ["VTCT"],
    ("hat yai", "hdy"): ["VTSS"],
    ("koh samui", "samui", "usm"): ["VTSM"],
    # Malaysia
    ("kuala lumpur", "kul"): ["WMKK"],
    ("penang", "pen"): ["WMKP"],
    ("langkawi", "lgk"): ["WMKL"],
    ("ipoh", "iph"): ["WMKI"],
    ("kuantan", "kua"): ["WMKD"],
    ("kota bharu", "kbr"): ["WMKC"],
    ("kuching", "kch"): ["WBGG"],
    ("sibu", "sbw"): ["WBGS"],
    ("kota kinabalu", "bki"): ["WBKK"],
    # Philippines
    ("manila", "mnl"): ["RPLL"],
    ("clark", "crk"): ["RPLC"],
    ("cebu", "ceb"): ["RPVM"],
    ("davao", "dvo"): ["RPMD"],
    ("iloilo", "ilo"): ["RPVI"],
    # Vietnam
    ("ho chi minh", "saigon", "sgn"): ["VVTS"],
    ("hanoi", "han"): ["VVNB"],
    ("da nang", "danang", "dad"): ["VVDN"],
    ("nha trang", "cxr"): ["VVCR"],
    ("phu quoc", "pqc"): ["VVPQ"],
    # Greater China
    ("hong kong", "hkg"): ["VHHH"],
    ("macau", "macao", "mfm"): ["VMMC"],
    ("taipei", "tpe"): ["RCTP"],
    ("kaohsiung", "khh"): ["RCKH"],
    ("taichung", "rmq"): ["RCMQ"],
    ("guangzhou", "can"): ["ZGGG"],
    ("shenzhen", "szx"): ["ZGSZ"],
    ("haikou", "hak"): ["ZJHK"],
    ("sanya", "syx"): ["ZJSY"],
    ("nanning", "nng"): ["ZGNN"],
    ("kunming", "kmg"): ["ZPPP"],
    ("guiyang", "kwe"): ["ZUGY"],
    ("chongqing", "ckg"): ["ZUCK"],
    ("chengdu", "ctu", "tfu"): ["ZUTF", "ZUUU"],
    ("xiamen", "xmn"): ["ZSAM"],
    ("fuzhou", "foc"): ["ZSFZ"],
    ("quanzhou", "jjn"): ["ZSQZ"],
    ("shantou", "swa"): ["ZGOW"],
    ("hangzhou", "hgh"): ["ZSHC"],
    ("ningbo", "ngb"): ["ZSNB"],
    ("shanghai", "pvg"): ["ZSPD"],
    ("nanjing", "nkg"): ["ZSNJ"],
    ("wuxi", "wux"): ["ZSWX"],
    ("hefei", "hfe"): ["ZSOF"],
    ("wuhan", "wuh"): ["ZHHH"],
    ("changsha", "csx"): ["ZGHA"],
    ("zhengzhou", "cgo"): ["ZHCC"],
    ("xian", "xi'an", "xiy"): ["ZLXY"],
    ("jinan", "tna"): ["ZSJN"],
    ("qingdao", "tao"): ["ZSQD"],
    ("tianjin", "tsn"): ["ZBTJ"],
    ("harbin", "hrb"): ["ZYHB"],
    # North Asia
    ("seoul", "incheon", "icn"): ["RKSI"],
    ("busan", "pus"): ["RKPK"],
    ("jeju", "cju"): ["RKPC"],
    ("okinawa", "naha", "oka"): ["ROAH"],
    ("osaka", "kix"): ["RJBB"],
    # South Asia and others
    ("bengaluru", "bangalore", "blr"): ["VOBL"],
    ("chennai", "maa"): ["VOMM"],
    ("hyderabad", "hyd"): ["VOHS"],
    ("kochi", "cochin", "cok"): ["VOCI"],
    ("trichy", "tiruchirappalli", "trz"): ["VOTR"],
    ("trivandrum", "thiruvananthapuram", "trv"): ["VOTV"],
    ("amritsar", "atq"): ["VIAR"],
    ("coimbatore", "cjb"): ["VOCB"],
    ("visakhapatnam", "vizag", "vtz"): ["VOVZ"],
    ("dhaka", "dac"): ["VGHS"],
    ("male", "maldives", "mle"): ["VRMM"],
    ("yangon", "rgn"): ["VYYY"],
    ("perth", "per"): ["YPPH"],
}

_COUNTRIES = {
    ("china",): ["guangzhou", "shenzhen", "haikou", "sanya", "nanning", "kunming",
                       "guiyang", "chongqing", "chengdu", "xiamen", "fuzhou", "quanzhou",
                       "shantou", "hangzhou", "ningbo", "shanghai", "nanjing", "wuxi",
                       "hefei", "wuhan", "changsha", "zhengzhou", "xian", "jinan",
                       "qingdao", "tianjin", "harbin"],
    ("india",): ["bengaluru", "chennai", "hyderabad", "kochi", "trichy", "trivandrum",
                      "amritsar", "coimbatore", "visakhapatnam"],
    ("indonesia",): ["jakarta", "bali", "surabaya", "medan", "palembang", "pekanbaru",
                             "lombok", "semarang", "yogyakarta", "balikpapan", "makassar",
                             "manado", "labuan bajo", "belitung", "pontianak"],
    ("thailand",): ["bangkok", "phuket", "krabi", "chiang mai", "chiang rai", "hat yai",
                         "koh samui"],
    ("malaysia",): ["kuala lumpur", "penang", "langkawi", "ipoh", "kuantan",
                            "kota bharu", "kuching", "sibu", "kota kinabalu"],
    ("philippines",): ["manila", "clark", "cebu", "davao", "iloilo"],
    ("vietnam",): ["ho chi minh", "hanoi", "da nang", "nha trang", "phu quoc"],
    ("taiwan",): ["taipei", "kaohsiung", "taichung"],
    ("japan",): ["osaka", "okinawa"],
    ("korea", "south korea"): ["seoul", "busan", "jeju"],
}

# Lookup tables built from the lists above
CITY_BY_KEY = {names[0]: codes for names, codes in _CITIES.items()}
_NAME_TO_KEY = {name: names[0] for names in _CITIES for name in names}
_COUNTRY_TO_CITIES = {name: cities for names, cities in _COUNTRIES.items() for name in names}
_COUNTRY_LABEL = {name: names[0].title() for names in _COUNTRIES for name in names}


def city_label(key: str) -> str:
    return key.upper() if len(key) == 3 else key.title()


_TOMORROW_WORDS = {"tomorrow", "tmr", "tmrw", "tomoro"}

# Time-of-day words -> period. The hour ranges live in bot.py (PERIOD_HOURS).
_PERIOD_WORDS = {
    "morning": {"morning", "mornin", "dawn", "sunrise", "breakfast", "early"},
    "day": {"afternoon", "arvo", "noon", "midday", "lunch", "evening"},
    "night": {"night", "nite", "tonight", "over night", "overnight", "midnight", "redeye"},
}
_LATE_PHRASES = re.compile(r"\b(?:too late|late flight|late one|late tonight)\b")
_FILLER = {"too", "late", "this", "the", "in", "a"}

_DAY_WORDS = (_TOMORROW_WORDS | {"today", "now"} | _FILLER
              | set().union(*_PERIOD_WORDS.values()))


def _period(words: list[str], low: str) -> str | None:
    """morning / day / night, or None when there is no signal (or it is contradictory)."""
    present = set(words) | ({"redeye"} if "red eye" in low else set())
    found = {p for p, ws in _PERIOD_WORDS.items() if present & ws}
    # "early" alone means morning, but "early evening" is evening
    if len(found) > 1 and "early" in present:
        found = {p for p, ws in _PERIOD_WORDS.items() if (present - {"early"}) & ws}
    if not found and _LATE_PHRASES.search(low):
        found = {"night"}
    return found.pop() if len(found) == 1 else None
# Airport codes that are also ordinary English words ("I can", "per day", "dad")
_ENGLISH_WORD_CODES = {"can", "per", "sub", "pen", "sin", "dad", "han", "tao", "lop"}
_TO_BEFORE = re.compile(r"(?:\bto|\bfor|->|→)\s*$")


@dataclass
class Query:
    kind: str                      # "flight" | "destination" | "country" | "unknown"
    days_ahead: int = 0            # 0 = today, 1 = tomorrow (Singapore time)
    ident: str = ""                # e.g. "TGW160" or "SQ8534"
    airports: list = field(default_factory=list)
    cities: list = field(default_factory=list)   # city keys, for kind == "country"
    label: str = ""
    period: str | None = None      # "morning" | "day" | "night" | None (all day)


def _flight(prefix: str, number: str, days: int) -> Query:
    number = str(int(number))  # drop leading zeros
    if prefix.lower() == "sq":
        return Query("flight", days, ident=f"SQ{number}", label=f"SQ{number}")
    return Query("flight", days, ident=f"TGW{number}", label=f"TR{number}")


def destination_query(key: str, days: int, period: str | None = None) -> Query:
    return Query("destination", days, airports=CITY_BY_KEY[key], label=city_label(key),
                 period=period)


def _find_city(raw: str, low: str, core: list[str]) -> str | None:
    """Return the city key the message is about, or None."""
    hits = []  # (position, key, follows "to")
    for name, key in _NAME_TO_KEY.items():
        if len(name) == 3 and name.isalpha():
            # IATA code: lowercase inside a sentence counts too ("going bkk"), except codes
            # that are everyday English words, which must be capitals or the whole message.
            if core == [name]:
                return key
            if name in _ENGLISH_WORD_CODES:
                pattern, text = rf"\b{name.upper()}\b", raw
            else:
                pattern, text = rf"\b{name}\b", low
        else:
            pattern, text = rf"\b{re.escape(name)}\b", low
        for m in re.finditer(pattern, text):
            hits.append((m.start(), key, bool(_TO_BEFORE.search(low[:m.start()]))))

    if not hits:
        return None
    targets = [h for h in hits if h[2]]
    if targets:                                   # "to Kunming"
        return max(targets)[1]
    keys = {h[1] for h in hits}
    non_home = keys - {"singapore"}
    if len(non_home) == 1:                        # "Kunming ... Singapore" -> Kunming
        return non_home.pop()
    return max(hits)[1]                           # otherwise the last one mentioned


def _find_country(low: str) -> str | None:
    for name in sorted(_COUNTRY_TO_CITIES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", low):
            return name
    return None


def parse(text: str) -> Query:
    raw = (text or "").strip()
    low = raw.lower()
    words = re.findall(r"[a-z0-9']+", low)
    days = 1 if set(words) & _TOMORROW_WORDS else 0
    core = [w for w in words if w not in _DAY_WORDS]
    q = _parse(raw, low, words, days, core)
    q.period = _period(words, low)
    return q


def _parse(raw: str, low: str, words: list[str], days: int, core: list[str]) -> Query:

    # 1. Flight number with an airline prefix, anywhere: "tr160", "TR 160", "SQ8534"
    m = re.search(r"\b(tr|tgw|sq)\s?-?(\d{1,4})\b", low)
    if m:
        return _flight(m.group(1), m.group(2), days)

    # 2. The message is only a number: "160"
    if len(core) == 1 and core[0].isdigit() and len(core[0]) <= 4:
        return _flight("tr", core[0], days)

    # 3. A city name or airport code
    key = _find_city(raw, low, core)
    if key:
        return destination_query(key, days)

    # 4. A country: let the user pick the city (no paid lookup yet)
    country = _find_country(low)
    if country:
        return Query("country", days, cities=_COUNTRY_TO_CITIES[country], label=_COUNTRY_LABEL[country])

    # 5. A 3-4 digit number inside a sentence, if it does not look like a time
    for m in re.finditer(r"(?<![\d:.])(\d{3,4})(?![\d:.])(?!\s?(?:am|pm|h\b|hrs))", low):
        if not re.search(r"\b(?:at|by|around|until|till|before|after)\s*$", low[:m.start()]):
            return _flight("tr", m.group(1), days)

    # 6. Any other 3- or 4-letter code typed on its own: "KTI", "WIII"
    if len(core) == 1 and re.fullmatch(r"[a-z]{3,4}", core[0]):
        return Query("destination", days, airports=[core[0].upper()], label=core[0].upper())

    return Query("unknown", days, label=raw)