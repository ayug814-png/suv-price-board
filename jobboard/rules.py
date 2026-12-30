"""What belongs on the board: which titles, which places, how much experience and how much pay.

To change what the board looks for, change the settings right below. Everything after them reads job ads.
"""
import html
import re
import unicodedata

MIN_PAY = 90_000  # dollars a year; a job is left out when even the top of its pay range is below this
MAX_YEARS = 10  # an engineer job that asks for this many years of experience, or more, is left out
HOURS_A_YEAR = 2080  # 40 hours x 52 weeks: how hourly pay is compared with yearly pay

SECTIONS = {
    1: "Mechanical Engineer",
    2: "Intermediate Mechanical Engineer",
    3: "Mechanical Designer",
    4: "Intermediate Mechanical Designer",
}
EXPERIENCE_COUNTS = (1, 2)  # for designers, experience doesn't matter

# Greater Sudbury and the towns around it: how an ad may write the name, and how the board shows it.
PLACES = {
    "lively": "Lively", "walden": "Walden", "naughton": "Naughton", "whitefish": "Whitefish", "chelmsford": "Chelmsford",
    "azilda": "Azilda", "rayside-balfour": "Rayside-Balfour", "dowling": "Dowling", "onaping falls": "Onaping Falls",
    "onaping": "Onaping", "levack": "Levack", "cartier": "Cartier", "val caron": "Val Caron", "val therese": "Val Therese",
    "val-therese": "Val Therese", "blezard valley": "Blezard Valley", "hanmer": "Hanmer", "valley east": "Valley East",
    "capreol": "Capreol", "skead": "Skead", "falconbridge": "Falconbridge", "garson": "Garson", "coniston": "Coniston",
    "nickel centre": "Nickel Centre", "wahnapitae": "Wahnapitae", "copper cliff": "Copper Cliff", "creighton": "Creighton",
    "worthington": "Worthington", "estaire": "Estaire", "wanup": "Wanup", "alban": "Alban", "french river": "French River",
    "noelville": "Noelville", "markstay-warren": "Markstay-Warren", "markstay": "Markstay", "warren": "Warren",
    "hagar": "Hagar", "st. charles": "St. Charles", "st-charles": "St. Charles", "st.-charles": "St. Charles",
    "killarney": "Killarney", "nairn centre": "Nairn Centre", "nairn": "Nairn Centre", "mckerrow": "McKerrow",
    "espanola": "Espanola", "webbwood": "Webbwood", "massey": "Massey",
    "greater sudbury": "Greater Sudbury", "sudbury": "Sudbury",  # last, so a more exact name wins
}
POSTAL_CODES = {"p3y": "Lively", "p3n": "Val Caron", "p3p": "Hanmer", "p3l": "Garson", "p5e": "Espanola", "p3": "Sudbury"}
# There are Sudburys (and Warrens, and Chelmsfords) in other countries.
ELSEWHERE = r"\b(?:massachusetts|ma|vermont|vt|michigan|mi|usa|united states|suffolk|essex|england|uk|united kingdom|nsw|australia)\b"


# --- Reading text ---------------------------------------------------------------------------------------------------

_PUNCTUATION = str.maketrans({
    **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-"), **dict.fromkeys("\u2018\u2019\u201b\u0060\u00b4", "'"),
    **dict.fromkeys("\u201c\u201d\u201f", '"'), **dict.fromkeys("\u00a0\u2002\u2003\u2007\u2009\u202f", " "),
    **dict.fromkeys("\u200b\u200c\u200d\ufeff\u00ad", None),
})
_LINE_BREAKS = re.compile(r"(?i)</?(?:p|div|br|li|ul|ol|h[1-6]|tr|td|th|table|section|article|header|footer|dl|dt|dd)\b[^>]*>")
_HIDDEN = re.compile(r"(?is)<(script|style|template|svg|noscript)\b.*?</\1\s*>|<!--.*?-->")


def tidy(text):
    """The same text with plain dashes, quotes and spaces."""
    return (text or "").translate(_PUNCTUATION)


def plain(text):
    """Lower case, no accents, single spaces: for comparing."""
    text = unicodedata.normalize("NFKD", tidy(text))
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).lower().split())


def text_of(markup):
    """The readable text of some HTML, one line per paragraph or bullet."""
    text = html.unescape(re.sub(r"<[^>]*>", " ", _LINE_BREAKS.sub("\n", _HIDDEN.sub(" ", markup or ""))))
    if re.search(r"(?i)</?(?:p|br|li|ul|div|strong|b)\b[^>]*>", text):  # some sites escape their HTML twice
        text = html.unescape(re.sub(r"<[^>]*>", " ", _LINE_BREAKS.sub("\n", text)))
    lines = (" ".join(tidy(line).split()) for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


# --- Titles ---------------------------------------------------------------------------------------------------------

_MECHANICAL = re.compile(r"\b(?:electro-?)?mechanical\b|\bmecaniques?\b")
_ENGINEER = re.compile(r"\bengineers?\b|\bengineering (?:lead|specialist|consultant)\b|\beit\b|\bingenieure?s?\b")
_DESIGNER = re.compile(r"\bdesigners?\b|\bdesign (?:specialist|lead)\b|\bconcept(?:eur|rice)s?\b")
_OTHER_JOBS = re.compile(
    r"\b(?:co-?op|students?|intern|interns|internship|summer|etudiante?s?|stagiaires?|professors?|instructors?|teachers?|sales|"
    r"recruiters?|stationary|power engineers?|operating engineers?|engineers? technicians?|engineers? technologists?)\b")
_INTERMEDIATE = re.compile(r"\bintermediate\b|\bintermediaire\b|\bint\. ")


def section(title):
    """The board section (1 to 4) a job title belongs in, or None when it's another kind of job."""
    title = plain(title)
    if not _MECHANICAL.search(title) or _OTHER_JOBS.search(title):
        return None
    intermediate = bool(_INTERMEDIATE.search(title))
    if _ENGINEER.search(title):
        return 2 if intermediate else 1
    if _DESIGNER.search(title):
        return 4 if intermediate else 3
    return None


def kind(number):
    return "engineer" if number in (1, 2) else "designer"


def level(title):
    """junior, intermediate, senior or regular: jobs at the same level are compared when pay has to be guessed."""
    title = plain(title)
    if re.search(r"\b(?:junior|jr|graduate|new grad|eit|in training|entry|trainee)\b", title):
        return "junior"
    if _INTERMEDIATE.search(title):
        return "intermediate"
    if re.search(r"\b(?:senior|sr|principal|chief|lead|staff)\b", title):
        return "senior"
    return "regular"


# --- Places ---------------------------------------------------------------------------------------------------------

def place(text, local=False):
    """The town in the Greater Sudbury area that a location names, or None when it's somewhere else.

    local: the site only lists jobs in the region, so a bare "Warren" is the one near Sudbury."""
    where = plain(text)
    if re.search(ELSEWHERE, where):
        return None
    code = re.search(r"\b(p3[abceg]|p3[lnpy]|p5e) ?(?:\d[a-z]\d)?\b", where)
    if code:
        return POSTAL_CODES.get(code[1], POSTAL_CODES["p3"])
    if not local and not re.search(r"\b(?:on|ontario)\b|sudbury", where):
        return None
    for name, shown in PLACES.items():
        if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", where):
            return shown
    return None


def exact_place(text):
    """The town in "the position will be based in Falconbridge, Greater Sudbury", when an ad's own text names one."""
    match = re.search(r"(?i)\b(?:position|role|job|work) (?:will be |is )?(?:based|located|situated) (?:in|at|out of) (?:our |the )?([^.\n]{3,60})", tidy(text))
    found = place(match[1] + ", ON") if match else None
    return found if found not in ("Sudbury", "Greater Sudbury") else None


# --- Experience -----------------------------------------------------------------------------------------------------

_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "sept": 7,
          "huit": 8, "neuf": 9, "dix": 10, "quinze": 15, "vingt": 20}
_WORD_NUMBER = re.compile(rf"\b({'|'.join(_WORDS)})\b(?:\s*\(\s*\d+\s*\))?", re.I)
_YEARS = re.compile(
    r"(?<![\d.,$/-])(?P<low>\d{1,2})\s*(?P<more1>\+|plus\b|or more\b|ou plus\b)?\s*"
    r"(?:(?:-|to|a|and|et|or)\s*(?P<high>\d{1,2})\s*\+?\s*)?-?\s*(?:years?|yrs?|ans|annees?)\b(?:'?s)?\s*"
    r"(?P<more2>\+|or more\b|ou plus\b)?")
# Years that aren't the applicant's: the company's age, a contract, a diploma, a driving record.
_NOT_BEFORE = re.compile(
    r"\b(?:our|the) (?:company|firm|teams?|people|staff|experts?|colleagues|group|organi[sz]ation)\b[^.]*$|"
    r"\bwe(?:'ve| have| bring| offer)\b[^.]*$|\b(?:past|last|next|every|within|celebrat\w+|founded|established|combined|mentor\w*)\b[^.]*$|"
    r"\b(?:program|contract|term|assignment|rotation|position|role) (?:spans?|lasts?|runs?|is|of|for)\W+(?:\w+ ){0,2}$")
_NOT_AFTER = re.compile(
    r"^\W*(?:of age|old\b|ago\b|in business|of (?:proven|success|history|innovation|excellence|growth|combined|service to|business)|"
    r"(?:[\w'/-]+ ){0,2}(?:contract|term|program|diploma|degree|college|university|warranty|apprenticeship|history|assignment)\b)")
_OPTIONAL_BEFORE = re.compile(r"\b(?:preferred|preferably|ideally|desired|nice to have|asset)\b[^.,]{0,40}$")
_OPTIONAL_AFTER = re.compile(r"\((?:preferred|an asset|asset)\)|\b(?:is|are|be|considered) (?:an? )?(?:strong |definite )?(?:asset|advantage|bonus|plus|preferred|desirable|desired|ideal)\b|"
                             r"\b(?:preferred|desirable|desired|an asset|a plus|a bonus)\W*$")
_ABOUT_WORK = re.compile(r"experien|\bpost-? ?grad|\b(?:similar|related|relevant) (?:role|position|field)|\bin (?:a|an|the|mining|industry|design)\b|"
                         r"\bas (?:a|an)\b|\b(?:minimum|at least|must have|requires?|required)\b")


def experience(text):
    """How much experience an ad asks for: {"low", "high", "optional", "text"}, or None when it doesn't say.

    When it asks for several things, the longest counts: "8 years as an engineer, 2 of them in mining" is 8."""
    asked, extras, labelled = [], [], 0
    # "Experience required:" on one line and "5 years or more" on the next belong together.
    text = re.sub(r"(?im)^(.{0,40}\bexp[eé]rience\b.{0,30}?):?[ \t]*\n(?=\W*(?:minimum |at least )?\d)", r"\1: ", tidy(text))
    for line in re.split(r"\n|[•·;]|(?<=[a-z)\d])[.?!]\s+(?=[A-Z\d])", text):
        line = plain(line)
        line = _WORD_NUMBER.sub(lambda m: str(_WORDS[m[1]]), line)
        found = []
        for match in _YEARS.finditer(line):
            before, after = line[:match.start()], line[match.end():]
            low, high = int(match["low"]), int(match["high"] or 0)
            stated = re.search(r"\b(?:minimum|min|at least|require\w*|must)\b", line)
            if low > 25 or (low >= 20 and not stated):  # "over 25 years of proven success" is about the company
                continue
            if _NOT_BEFORE.search(before[-90:]) or _NOT_AFTER.search(after[:60]) or re.search(r"\bdriv(?:er|ing)|\babstract\b", line):
                continue
            listed = re.search(r"^\W*[\w ,./&-]{2,60}:\s*$", before) and re.match(r"\s*\((?:preferred|required)\)|\s*$", after)
            if not (_ABOUT_WORK.search(line) or listed):  # listed: "Welding: 5 years (preferred)", as on Indeed
                continue
            if re.search(r"\b(?:up to|less than|under|maximum(?: of)?|jusqu'a)\s*$", before):
                low, high = 0, low
            # "10 years preferred" is optional; "10 years, preferably in mining" and "10 years, and a P.Eng. is an asset" aren't.
            clause = re.split(r",|\band an?\b|\bminimum\b|\brequired\b", after)[0]
            optional = bool(_OPTIONAL_BEFORE.search(before) or _OPTIONAL_AFTER.search(clause))
            found.append((low, high if high > low else None, match.start(), match.end(), optional))
        if not found:
            continue
        labelled += bool(re.search(r"\b(?:junior|intermediate|senior)\b\W{0,3}(?:level)?\W{0,3}$", line[:found[0][2]]))
        either = any(re.search(r"\bor\b", line[a[3]:b[2]]) for a, b in zip(found, found[1:]))  # "5 with a degree or 10 without"
        firm = [f for f in found if not f[4]] or found
        pick = (min if either else max)(firm, key=lambda f: f[0])
        (extras if pick[4] else asked).append(pick)
    if not (asked or extras):
        return None
    low, high, *_ = (min if labelled > 1 else max)(asked or extras, key=lambda f: f[0])
    return {"low": low, "high": high, "optional": not asked, "text": years_text(low, high) + ("" if asked else " (preferred)")}


def years_text(low, high):
    if not low:
        return f"Up to {high} years"
    return f"{low}\u2013{high} years" if high else f"{low}+ years"


# --- Pay ------------------------------------------------------------------------------------------------------------

_NUMBER = r"(?:\d{1,3}(?:[, ]\d{3})+|\d{1,6})(?:\.\d{1,2})?"
_PAY = re.compile(
    rf"(?:(?:c(?:a|ad|dn)?\s*)?\$\s*(?P<a>{_NUMBER})\s*(?P<ak>k\b)?|(?P<fa>\d{{2,3}}(?:[ ,]\d{{3}}|,\d{{2}})?)\s*\$)"
    rf"(?P<unit1>\s*(?:/|per |an |a )\s*(?:hour|hr|year|yr|annum))?"
    rf"(?:\s*(?:-|to|and|a|\u00e0|up to)\s*(?:(?:c(?:a|ad|dn)?\s*)?\$?\s*(?P<b>{_NUMBER})\s*(?P<bk>k\b)?(?:\s*\$)?))?(?P<plus>\s*\+)?", re.I)
_BARE_PAY = re.compile(rf"\bCAD\s*(?P<a>{_NUMBER})\s*(?:-|to)?\s*(?P<b>{_NUMBER})\s*per\s*(?:hour|year|annum)", re.I)
_UNITS = (("hour", r"\bhour(?:ly)?\b|\bhr\b|/\s*h\b|\bheure\b", HOURS_A_YEAR), ("day", r"\bday\b|\bdaily\b", 260),
          ("two weeks", r"\bbi-?weekly\b", 26), ("week", r"\bweek(?:ly)?\b", 52), ("month", r"\bmonth(?:ly)?\b", 12),
          ("year", r"\byear(?:ly)?\b|\byr\b|\bannual(?:ly)?\b|\bannum\b|\bpar an(?:nee)?\b", 1))
_ABOUT_PAY = re.compile(r"salar|\bpay\b|\bpays\b|\bpaid\b|compensation|\bwages?\b|remunerat|\brange\b|\brate\b|\bhourly\b|\bannual|\bearn|"
                        r"per (?:hour|year|annum)|an hour|a year|/ ?(?:hr|hour|year|yr)\b|yearly|salaire|r[eé]mun[eé]r|\btaux horaire", re.I)
_NOT_PAY_BEFORE = re.compile(r"(?:bonus|allowance|budgets?|revenues?|valued?|worth|referral|reimburse\w*|spending|account|premium|discount|"
                             r"wellness|fitness|coverage|insurance|contribut\w+|projects?|allocations?|primes?|remboursements?)\b[^$]{0,30}$", re.I)
_NOT_PAY_AFTER = re.compile(r"^\s*(?:million|billion|m\b|mm\b|b\b|sign|bonus|referral|allowance|premium|deductible)", re.I)
_EXTRAS_AFTER = re.compile(r"^[^$.]{0,45}\b(?:allowance|reimburse\w*|bonus|subsidy|credit|account|gift|donation|deductible)\b", re.I)  # "$250 annual shoe allowance"
_PROVINCES = re.compile(r"\b(?:AB|BC|MB|NB|NL|NS|NT|NU|ON|PE|PEI|QC|SK|YT|Alberta|British Columbia|Manitoba|New Brunswick|Newfoundland|"
                        r"Nova Scotia|Ontario|Quebec|Saskatchewan)\b")


def pay(text, shown_as_pay=False):
    """The pay an ad states: {"low", "high", "unit", "text"}, or None. low or high is None in "up to $95,000" or "from $85,000".

    shown_as_pay: the site itself labels this text as the pay, so no words around it are needed to tell."""
    text = " ".join(tidy(text).split())
    found, end, table = [], 0, None  # end: where the last amount ended; table: the same for the last row of a list by province
    for match in [*_PAY.finditer(text), *_BARE_PAY.finditer(text)]:
        groups = match.groupdict()
        low, high = _amount(groups["a"] or groups.get("fa")), _amount(groups["b"])
        if low is None:
            continue
        provinces = set(_PROVINCES.findall(text[max(end, match.start() - 80):match.start()]))
        next_row = bool(provinces) and table is not None and match.start() - table < 60
        end = match.end()
        if groups.get("ak") or (groups.get("bk") and low < 1000):
            low *= 1000
        if high is not None and (groups.get("bk") or (groups.get("ak") and high < 1000)):
            high *= 1000
        before, after = text[max(0, match.start() - 90):match.start()], text[match.end():match.end() + 60]
        if high is not None and high < low:  # not a range after all: "$45 to 3 people"
            high = None
        unit = _unit((groups.get("unit1") or "") + " " + match[0] if match.re is _BARE_PAY else (groups.get("unit1") or ""), after, before, low)
        if not unit or _NOT_PAY_AFTER.search(after) or (high is None and _EXTRAS_AFTER.search(after)):
            continue
        near = before[-60:] + " " + after[:30]
        if not (shown_as_pay or next_row) and (not _ABOUT_PAY.search(before + " " + after[:40]) or (_NOT_PAY_BEFORE.search(before[-50:]) and not _ABOUT_PAY.search(before[-25:]))):
            continue
        if high is None:
            if re.search(r"\b(?:up to|maximum(?: of)?|max)\s*$", before, re.I):
                low, high = None, low
            elif not (groups.get("plus") or re.search(r"\b(?:from|starting (?:at|from)|starts at|minimum(?: of)?|at least)\s*$", before, re.I)):
                if not (shown_as_pay or next_row) and not _ABOUT_PAY.search(near):
                    continue
                high = low
        if provinces:
            table = match.end()
        found.append(({"low": low, "high": high, "unit": unit}, provinces))
    # Some employers list a range per province: take Ontario's.
    ours = [p for p, provinces in found if provinces & {"ON", "Ontario"}] or [p for p, provinces in found if not provinces]
    if not ours:
        return None
    return {**ours[0], "text": pay_text(ours[0])}


def pay_from_data(low, high, unit):
    """Pay from a site's data fields, such as a JobPosting's baseSalary."""
    low, high = _amount(str(low or "")) or None, _amount(str(high or "")) or None
    if not (low or high):
        return None
    unit = _unit(str(unit or ""), "", "", low or high)
    if not unit:
        return None
    if low and high and high < low:
        low, high = high, low
    stated = {"low": low, "high": high, "unit": unit}
    return {**stated, "text": pay_text(stated)}


def _amount(text):
    digits = re.sub(r"[ ,](?=\d{3})", "", (text or "").strip()).replace(",", ".")
    try:
        return float(digits) if digits else None
    except ValueError:
        return None


def _unit(stated, after, before, amount):
    """hour, day, week, two weeks, month or year: as stated next to the amount if that's believable, else from its size."""
    believable = {"hour": (14, 400), "day": (120, 3000), "week": (500, 8000), "two weeks": (1000, 16000), "month": (2000, 40000), "year": (24000, 600000)}
    for text in (f"{stated} {after[:30]}", before[-40:]):
        named = sorted((m.start(), name) for name, pattern, _ in _UNITS if (m := re.search(pattern, text, re.I)))
        for _, name in named:
            if believable[name][0] <= amount <= believable[name][1]:
                return name
    return "year" if 24000 <= amount <= 600000 else "hour" if 14 <= amount <= 400 else None


def yearly(stated):
    """(low, high) in dollars a year; an open end is None."""
    times = {name: factor for name, _, factor in _UNITS}[stated["unit"]]
    return tuple(None if v is None else v * times for v in (stated["low"], stated["high"]))


def pay_text(stated):
    def money(value):
        return f"${value:,.2f}" if value % 1 else f"${value:,.0f}"
    low, high, unit = stated["low"], stated["high"], stated["unit"]
    amount = f"Up to {money(high)}" if low is None else f"From {money(low)}" if high is None \
        else money(low) if low == high else f"{money(low)}\u2013{money(high)}"
    return f"{amount} {'an' if unit == 'hour' else 'every' if unit == 'two weeks' else 'a'} {unit}"


def pay_verdict(stated):
    """How pay compares with MIN_PAY: "all" of the range reaches it, "part" of it does, or the job pays "under" it."""
    low, high = yearly(stated)
    if high is not None and high < MIN_PAY:
        return "under"
    return "all" if low is not None and low >= MIN_PAY else "part"
