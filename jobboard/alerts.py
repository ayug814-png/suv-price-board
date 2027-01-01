"""Reads the job alert emails that Indeed and LinkedIn send. Neither site lets a program search it, so their alerts are
forwarded to the website (see “Email alerts” in the README), which keeps each email for the next search.

The links in these emails are personal: they can sign their owner in. So only the job's number is taken from them."""
import re
from datetime import datetime, timedelta, timezone
from email import message_from_bytes, policy
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlencode

from . import rules
from .search import HERE

# Who the alerts come from. site/worker.js takes in mail from these only, so a change here needs the same change there.
SENDERS = {"donotreply@jobalert.indeed.com": "indeed", "alert@indeed.com": "indeed", "jobalerts-noreply@linkedin.com": "linkedin"}
SITE_LINK = {"indeed": re.compile(r"https://[\w.-]*\bindeed\.com/[^\s\"<>]*"), "linkedin": re.compile(r"https://[\w.-]*\blinkedin\.com/(?:comm/)?jobs/view/[^\s\"<>]*")}
JOB_LINK = re.compile(r"indeed\.com/(?:rc/clk|pagead/clk|viewjob)|linkedin\.com/(?:comm/)?jobs/view/")
JOB_PAGE = {"indeed": "https://ca.indeed.com/viewjob?jk={}", "linkedin": "https://www.linkedin.com/jobs/view/{}/"}  # a job's page, by its number
_ANNOUNCES = re.compile(r"\b[1-9]\d*\+? (?:new|nouve\w+)\b.{0,80}?\b(?:jobs?|emplois?|offres?)\b")  # "3 new mechanical engineer jobs"


def read(raw):
    """What one email (its bytes) says, or None when it isn't a job alert: {"site", "sent", "jobs"}.

    sent is when it was sent. Each job is a dict: title, employer, where and url, and pay, excerpt and posted when they're given.
    One that couldn't be read has only its url, and the rest is empty. jobs is None when the email lists jobs and none could be."""
    message = message_from_bytes(raw, policy=policy.default)
    site = SENDERS.get(parseaddr(_header(message, "from"))[1].lower())
    if not site:
        return None
    try:
        sent = parsedate_to_datetime(_header(message, "date"))
        sent = sent if sent.tzinfo else sent.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        sent = datetime.now(timezone.utc)
    sent = sent.astimezone(HERE)
    try:
        text, page = rules.tidy(_half(message, "plain")), _half(message, "html")
        # Each job as lines of text: from the email's plain half, and again from its HTML half.
        plain, shown = _by_job(_cards(text, SITE_LINK[site])), _by_job(_page_cards(page, SITE_LINK[site]))
        jobs = _indeed(plain, shown, sent) if site == "indeed" else _linkedin(plain, shown)
        says = " ".join([_header(message, "subject"), text, rules.text_of(page)])
        if not any(job["title"] for job in jobs) and (JOB_LINK.search(text + page) or _ANNOUNCES.search(rules.plain(says))):
            jobs = None
    except Exception:  # an email can be malformed in endless ways, and one mustn't stop the search
        jobs = None
    return {"site": site, "sent": sent, "jobs": jobs}


def _header(message, name):
    return next((str(value) for key, value in message.raw_items() if key.lower() == name), "")


def _half(message, kind):
    part = message.get_body((kind,))
    if not part:
        return ""
    body = part.get_payload(decode=True) or b""
    try:
        return body.decode(part.get_content_charset() or "utf-8", "replace")
    except LookupError:  # a character set nobody has heard of
        return body.decode("utf-8", "replace")


def _cards(text, link):
    """(link, lines) for each job in plain text: a job's lines stand between the address before it and its own. A blank line is ""."""
    lines = []
    for line in text.splitlines():
        line = " ".join(line.split())
        if found := link.search(line):
            yield found[0], lines
            lines = []
        elif "https://" in line:
            lines = []
        else:
            lines.append(line if line.strip("-_=*") else "")


def _by_job(cards):
    """{the job's number, or its link when that has none: its lines}. An email can link to a job several times, with a different
    personal link each time."""
    jobs = {}
    for link, lines in cards:
        found = re.search(r"/jobs/view/(?:[^/?]*-)?(\d+)|[?&]jk=([0-9a-f]{16})\b", link)
        jobs.setdefault(found[1] or found[2] if found else link, []).extend(lines)
    return jobs


def _unread(site, number):
    return {"title": "", "employer": "", "where": "", "url": JOB_PAGE[site].format(number)}


def _page_cards(page, link):
    """The same from HTML, where a job's title is its link, and the rest follows."""
    reader, current, lines = _Page(), None, []
    reader.feed(page)
    for address, line in [*reader.lines, ("", None)]:
        if line is None or link.match(address) and address != current:
            if current:
                yield current, lines
            current, lines = address, []
        if current:
            lines.append(line)


class _Page(HTMLParser):
    """The lines of text on a page, each with the address it links to."""
    WITHIN_A_LINE = ("b", "strong", "em", "i", "span", "font", "img")

    def __init__(self):
        super().__init__()
        self.lines, self.links, self.text, self.hidden = [], [], "", False

    def end_line(self):
        if text := " ".join(rules.tidy(self.text).split()):
            self.lines.append((self.links[-1] if self.links else "", text))
        self.text = ""

    def handle_starttag(self, tag, attributes):
        if tag not in self.WITHIN_A_LINE:
            self.end_line()
        if tag == "a":
            self.links.append(dict(attributes).get("href") or "")
        self.hidden = tag in ("style", "script", "title")

    def handle_endtag(self, tag):
        if tag not in self.WITHIN_A_LINE:
            self.end_line()
        if tag == "a" and self.links:
            self.links.pop()
        self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.text += data


# --- Indeed ---------------------------------------------------------------------------------------------------------
# Title; "employer - town", or a line each in HTML; then, when they're given, the pay, a few words about the job, and its age.

_AGE = re.compile(r"(?:posted )?(?:(\d+)\+? days? ago|\d+ (?:hour|minute)s? ago|just posted|today|(yesterday)|il y a (\d+)\+? jours?|il y a \d+ (?:heure|minute)s?|publie a l'instant|aujourd'hui|(hier))")


def _indeed(plain, shown, sent):
    jobs = {}
    for number in {**plain, **shown}:
        job = _indeed_job(number, plain.get(number, []), sent) or _indeed_job(number, shown.get(number, []), sent)
        if job:  # a paid ad can have a different link in each half, or be in only one of them
            jobs.setdefault((job["title"], job["employer"], job["where"]), job)
        elif not number.startswith("https:"):
            jobs[number] = _unread("indeed", number)
    return list(jobs.values())


def _indeed_job(number, lines, sent):
    # The last lines without a gap: a greeting can stand before the first job.
    blocks = [block.split("\n") for block in "\n".join(lines).split("\n\n")]
    lines = [line for line in next((block for block in reversed(blocks) if len(block) > 1), []) if line and not re.fullmatch(r"[\d.]+", line)]  # a number is the employer's rating
    age = next(filter(None, (_AGE.fullmatch(rules.plain(line)) for line in lines)), None)
    if len(lines) < 2 or number.startswith("https:") and not (age or JOB_LINK.search(number)):
        return None
    title, employer, *more = lines
    more = [line for line in more if not re.search(r"(?i)\bestim.*\$|\$.*\bestim", line)]  # Indeed's own guess at the pay
    name, dash, where = employer.rpartition(" - ")
    if dash and (rules.place(where) or not (more and rules.place(more[0]))):
        employer = name
    else:
        where, more = (more[0], more[1:]) if more else ("", [])
    job = {"title": title, "employer": employer, "where": where, "url": _indeed_link(number, title, employer, where), "excerpt": " ".join(more)}
    if age:
        job["posted"] = (sent - timedelta(days=1 if age[2] or age[4] else int(age[1] or age[3] or 0))).strftime("%Y-%m-%d")
    if pay := next((line for line in more if "$" in line and len(line) < 70), None):
        job["pay"] = rules.pay(pay, shown_as_pay=True)
    return job


def _indeed_link(number, title, employer, where):
    if number.startswith("https:"):  # paid ads have only a personal link, but a search for the job finds it just as well
        return "https://ca.indeed.com/jobs?" + urlencode({"q": f"{title} {employer}", "l": where})
    return JOB_PAGE["indeed"].format(number)


# --- LinkedIn -------------------------------------------------------------------------------------------------------
# Title, employer and town on a line each. The HTML half has "employer · town (On-site)" on one line, and it alone gives the pay.

_GREETING = re.compile(r"your job alert\b|votre alerte\b|.*\bjobs?\b.*\bmatch|.*\bcorrespond\w* a vos\b")
_WORKPLACE = re.compile(r" ?\((?:remote|hybrid|on-?site|à distance|hybride|sur site)\)$", re.I)


def _linkedin(plain, shown):
    jobs = []
    for number in {**plain, **shown}:
        lines, page_lines = ([line for line in cards.get(number, []) if line] for cards in (plain, shown))
        if page_lines and page_lines[0] in lines:  # that's the title, so anything before it is a greeting
            lines = lines[lines.index(page_lines[0]):]
        while lines and _GREETING.match(rules.plain(lines[0])):
            lines = lines[1:]
        if len(lines) < 3 and len(page_lines) > 1:
            lines = [page_lines[0], *page_lines[1].split(" · "), *page_lines[2:]]
        if len(lines) < 3:
            jobs.append(_unread("linkedin", number))
            continue
        title, employer, where = lines[:3]
        pay = next(filter(None, (rules.pay(line, shown_as_pay=True) for line in page_lines[2:5] if "$" in line and len(line) < 70)), None)
        jobs.append({"title": title, "employer": employer, "where": _WORKPLACE.sub("", where), "url": JOB_PAGE["linkedin"].format(number), "pay": pay})
    return jobs

