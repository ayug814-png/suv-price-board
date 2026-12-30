"""Where the board looks for jobs: SOURCES, at the bottom, lists every site.

Each source has search(), which returns the matching ads it lists now, and read(), which fetches the rest of one ad. An ad is
a dict: title, employer, place (its town in the Greater Sudbury area) and url, plus what the site adds to that:
    also      other towns the same job is offered in
    posted    the date it was posted, and closes, the last day to apply (YYYY-MM-DD)
    text      the whole ad; excerpt, only the start of it
    pay       the pay as the site shows it (see rules.pay)
    terms     "Contract" when it isn't a permanent job
"""
import html
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlencode, urljoin

from . import rules
from .web import Failed, Gone, host_of

# Sites that show ads to people but turn robots away. The board links to them and never tries to read them.
NO_ROBOTS = ("indeed.com", "careerbeacon.com", "eluta.ca", "jobillico.com", "linkedin.com", "workopolis.com", "glassdoor.ca", "monster.ca")


class Unreadable(Failed):
    """The site answered, but not in the layout this file knows: it was probably redesigned."""


def ad(title, employer, where, url, local=False, **more):
    """One ad, or None when its title or its place isn't what the board is for. `where` is one location or a list."""
    title = " ".join(rules.text_of(title).split())
    towns = [where] if isinstance(where, str) else [town for town in where if town]
    here = [town for town in towns if rules.place(town, local)]
    if not rules.section(title) or not here:
        return None
    also = [town.split(",")[0].strip() for town in towns if town not in here]
    return {"title": title, "employer": " ".join(rules.text_of(employer).split()), "place": rules.place(here[0], local), "url": url,
            **({"also": also} if also else {}), **{key: value for key, value in more.items() if value}}


def kept(ads):
    return [found for found in ads if found]


def day(value):
    """YYYY-MM-DD from the ways sites write a date, or ""."""
    value = str(value or "").strip()
    if match := re.match(r"\d{4}-\d{2}-\d{2}", value):
        return match[0]
    for form in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y"):
        try:
            return datetime.strptime(value, form).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def terms(text):
    """"Contract" when an ad says the job isn't permanent."""
    text = rules.plain(text)
    contract = r"\b(?:contract (?:position|role|opportunity|assignment)|(?:position|role|opportunity)\W+contract\b|contract\W+\d+|\d+[- ]months? (?:contract|term)|fixed[- ]term|temporary (?:position|role|contract)|(?:job )?type:? contract)\b"
    return "Contract" if re.search(contract, text) else ""


def open_ad(page):
    """The page, unless it says that the job is closed. Only what people see counts: scripts hold such messages on every page."""
    closed = r"(?i)\b(?:job|position|posting|ad|offer|vacancy)\b[^.\n]{0,60}\b(?:is no longer (?:available|active|open|accepting)|has expired|is (?:now )?closed)\b"
    if re.search(closed, rules.text_of(page)):
        raise Gone("the ad says the job is closed")
    return page


def job_posting(page):
    """What a page's JobPosting data (made for search engines) says about the job; {} without any."""
    for block in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(block, strict=False)
        except ValueError:
            continue
        for item in data if isinstance(data, list) else data.get("@graph", [data]):
            if not isinstance(item, dict) or item.get("@type") != "JobPosting":
                continue
            text = rules.text_of(item.get("description"))
            salary = item.get("baseSalary") if isinstance(item.get("baseSalary"), dict) else {}
            value = salary.get("value") if isinstance(salary.get("value"), dict) else salary
            stated = rules.pay_from_data(value.get("minValue") or value.get("value"), value.get("maxValue") or value.get("value"), value.get("unitText"))
            kinds = json.dumps(item.get("employmentType") or "").upper()
            found = {"text": text, "pay": stated, "posted": day(item.get("datePosted")),
                     "terms": terms(text) or ("Contract" if ("CONTRACT" in kinds or "TEMPORARY" in kinds) and "PERMANENT" not in kinds else "")}
            return {key: value for key, value in found.items() if value}
    return {}


class Source:
    own = True  # an employer's own careers site; False for a job site with many employers' ads
    complete = True  # it lists all the employer's jobs, so an ad elsewhere that it doesn't have is closed or a reworded copy
    keeps = None  # how long to keep an ad that's no longer listed, for a site that shows different ones each time

    def __init__(self, id, name, home):
        self.id, self.name, self.home = id, name, home

    def search(self, web):
        raise NotImplementedError

    def read(self, web, found):
        """The rest of one ad (text, pay, posted, closes, terms). {} when the list already had everything."""
        return {}


# --- Job sites ------------------------------------------------------------------------------------------------------

class JobsInTheNorth(Source):
    """Workforce Planning for Sudbury & Manitoulin collects local ads from Indeed, CareerBeacon, Eluta and others."""
    own = complete = False

    def search(self, web):
        ads = {}
        for words in ("mechanical engineer", "mechanical designer"):
            page = web.text("https://www.jobsinthenorth.ca/jobs/?" + urlencode({"search": words, "perpage": 100}))
            cards = re.findall(r'<article data-target="job-post-list-item".*?</article>', page, re.S)
            if not cards:
                raise Unreadable("Jobs in the North's list has changed")
            for card in cards:
                link = re.search(r"<a\b[^>]*\bjob-posting-link\b[^>]*>", card)
                if not link:
                    continue
                shown = {key: html.unescape(value) for key, value in re.findall(r'([\w-]+)="([^"]*)"', link[0])}
                excerpt = rules.text_of((re.search(r'job-posting-list-item-excerpt">(.*?)</p>', card, re.S) or ["", ""])[1])
                region = html.unescape((re.search(r'data-test-region="([^"]*)"', card) or ["", ""])[1])
                found = ad(shown.get("data-job-title", ""), shown.get("data-employer", ""), region, shown.get("href", ""), local=True,
                           posted=day((re.search(r"\d{4}-\d{2}-\d{2}", excerpt) or [""])[0]), excerpt=excerpt.split("Short Description:")[-1].strip(),
                           terms="Contract" if 'data-test-duration="contract"' in card or "This is a Full Time Contract" in excerpt else "")
                if found:
                    ads[found["url"]] = found
        return list(ads.values())

    def read(self, web, found):
        """Reads the original ad where its site allows that."""
        if any(host_of(found["url"]).endswith(site) for site in NO_ROBOTS):
            return {}
        page = open_ad(web.text(found["url"]))
        if host_of(found["url"]).endswith("agilus.ca"):  # no JobPosting data there, but the page holds little else than the ad
            text = rules.text_of(page)
            return {"text": text, "terms": terms(text)}
        return job_posting(page)


class Talent(Source):
    own = complete = False
    keeps = timedelta(days=3)

    def search(self, web):
        ads = {}
        for words in ("mechanical-engineer", "mechanical-designer"):
            for town in ("greater-sudbury-on", "espanola-on"):
                page = web.text(f"https://ca.talent.com/jobs/k-{words}-l-{town}")
                cards = re.findall(r'<article class="JobCard_card.*?</article>', page, re.S)
                if not cards and town == "greater-sudbury-on":
                    raise Unreadable("Talent.com's list has changed")
                for card in cards:
                    def part(name):
                        return rules.text_of((re.search(rf'class="JobCard_{name}__[^"]*"[^>]*>(.*?)</(?:h2|span)>', card, re.S) or ["", ""])[1])
                    link = re.search(r'href="(/view\?id=\d+)', card)
                    tags = rules.text_of((re.search(r'<div class="style_tagsJob.*?(?=<p class="JobCard_snippet|</article>)', card, re.S) or [""])[0])
                    excerpt = rules.text_of((re.search(r'class="JobCard_snippet[^>]*>(.*?)<a\b', card, re.S) or ["", ""])[1])
                    found = link and ad(part("title"), part("company"), part("location"), "https://ca.talent.com" + link[1], excerpt=excerpt,
                                        posted=day((re.search(r'dateTime="([^"]+)"', card) or ["", ""])[1]), pay=rules.pay(tags, shown_as_pay=True),
                                        terms="Contract" if re.search(r"contract|temporary", tags, re.I) and "Permanent" not in tags else "")
                    if found:
                        ads[found["url"]] = found
        return list(ads.values())

    def read(self, web, found):
        page = open_ad(web.text(found["url"]))
        if details := job_posting(page):
            return details
        text = rules.text_of(page)  # some ads come without JobPosting data
        start, end = text.find("\nJob description\n"), text.find("\nCreate a job alert")
        if start < 0:
            raise Unreadable("Talent.com's job page has changed")
        text = text[start:end if end > start else None]
        return {"text": text, "terms": terms(text)}


class Trabajo(Source):
    own = complete = False

    def search(self, web):
        ads = {}
        for path in ("jobs-mechanical+engineer/greater+sudbury", "jobs-mechanical+designer/sudbury"):
            for number in (1, 2):
                page = web.text(f"https://ca.trabajo.org/{path}" + (f"?page={number}" if number > 1 else ""))
                cards = re.findall(r'<li class="nf-job.*?</li>', page, re.S)
                if not cards and number == 1:
                    raise Unreadable("Trabajo's list has changed")
                for card in cards:
                    def part(pattern):
                        return rules.text_of((re.search(pattern, card, re.S) or ["", ""])[1])
                    badges = [rules.text_of(badge) for badge in re.findall(r'<span class="to-badge[^"]*">(.*?)</span>', card, re.S)]
                    url = html.unescape((re.search(r'data-url="([^"]+)"', card) or ["", ""])[1])
                    found = ad(part(r'<h3 class="serp-row-title">(.*?)</h3>'), part(r'<a [^>]*class="to-company-link"[^>]*>(.*?)</a>'),
                               part(r'<span class="serp-meta-location">(.*?)</span>'), url, local=True, excerpt=part(r'<p class="serp-excerpt">(.*?)</p>'),
                               pay=rules.pay(" ".join(b for b in badges if "$" in b), shown_as_pay=True), terms="Contract" if "Contract" in badges else "")
                    if found:
                        ads[found["url"]] = found
        return list(ads.values())

    def read(self, web, found):
        return job_posting(open_ad(web.text(found["url"])))


class JobBank(Source):
    """The Government of Canada's job site: everything it lists within 100 km of Sudbury. (Its RSS feed ignores the search words.)"""
    own = complete = False

    def search(self, web):
        ads = {}
        for words in ("mechanical engineer", "mechanical designer", "mechanical"):
            page = web.text("https://www.jobbank.gc.ca/jobsearch/jobsearch?" + urlencode({"searchstring": words, "mid": 22420, "d": 100, "sort": "D"}))
            if 'id="results-count"' not in page:
                raise Unreadable("Job Bank's list has changed")
            for card in re.findall(r"<article\b.*?</article>", page, re.S):
                def part(name):
                    return " ".join(rules.text_of((re.search(rf'class="{name}"[^>]*>(.*?)</(?:li|span>\s*</h3)>', card, re.S) or ["", ""])[1]).split())
                link = re.search(r'href="(/jobsearch/jobposting/\d+)', card)
                found = link and ad(part("noctitle").title(), part("business"), part("location").removeprefix("Location "), "https://www.jobbank.gc.ca" + link[1],
                                    posted=day(part("date")), pay=rules.pay(part("salary"), shown_as_pay=True))
                if found:
                    ads[found["url"]] = found
        return list(ads.values())

    def read(self, web, found):
        page = open_ad(web.text(found["url"]))
        text = rules.text_of(page)
        text = text[text.find("Job details") if "Job details" in text else 0:].split("Important notice:")[0]
        return {"text": text, "terms": terms(text)}


# --- Employers' own careers sites -----------------------------------------------------------------------------------

class Oracle(Source):
    """Careers sites run on Oracle (WSP, EXP)."""

    def __init__(self, id, name, host, site):
        super().__init__(id, name, f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/jobs?keyword=mechanical%20sudbury")
        self.host, self.site = host, site

    def search(self, web):
        def ask(question):
            return web.json(f"https://{self.host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList.secondaryLocations"
                            f"&finder=findReqs;siteNumber={self.site},facetsList=LOCATIONS,{question}")["items"][0]
        try:
            # Asking by place finds jobs that a search for "mechanical sudbury" misses, but takes the site's own number for Sudbury.
            places = {town["Id"] for town in ask("limit=10,keyword=sudbury,sortBy=RELEVANCY")["locationsFacet"] if town["Name"].startswith("Sudbury,")}
            jobs = [job for place in places for job in ask(f"limit=200,selectedLocationsFacet={place},sortBy=POSTING_DATES_DESC")["requisitionList"]]
        except (KeyError, IndexError, TypeError):
            raise Unreadable(f"{self.name}'s job list has changed")
        return kept(ad(job["Title"], self.name, [job.get("PrimaryLocation"), *(town.get("Name") for town in job.get("secondaryLocations") or [])],
                       f"https://{self.host}/hcmUI/CandidateExperience/en/sites/{self.site}/job/{job['Id']}", posted=day(job.get("PostedDate")), ref=str(job["Id"]))
                    for job in jobs)

    def read(self, web, found):
        data = web.json(f"https://{self.host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true"
                        f"&finder=ById;Id=%22{found['ref']}%22,siteNumber={self.site}")
        try:
            details = data["items"][0]
        except (KeyError, IndexError):
            raise Unreadable(f"{self.name}'s job page has changed")
        text = rules.text_of("\n".join(details.get(part) or "" for part in ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")))
        return {"text": text, "terms": terms(text), "closes": day(details.get("ExternalPostedEndDate"))}


class SuccessFactors(Source):
    """Careers sites run on SAP SuccessFactors (Hatch, Komatsu)."""

    def __init__(self, id, name, host):
        super().__init__(id, name, f"https://{host}/search/?q=mechanical&locationsearch=sudbury")
        self.host = host

    def search(self, web):
        page = web.text(self.home)
        if "keywordsearch" not in page and "data-row" not in page:
            raise Unreadable(f"{self.name}'s job list has changed")
        ads = []
        for row in re.findall(r'<tr class="data-row".*?</tr>', page, re.S):
            link = re.search(r'<a [^>]*class="jobTitle-link"[^>]*>(.*?)</a>', row, re.S)
            path = re.search(r'href="(/job/[^"]+)"', row)
            place = rules.text_of((re.search(r'<span class="jobLocation">(.*?)</span>', row, re.S) or ["", ""])[1])
            posted = rules.text_of((re.search(r'<span class="jobDate">(.*?)</span>', row, re.S) or ["", ""])[1])
            ads.append(link and path and ad(link[1], self.name, place, urljoin(f"https://{self.host}", html.unescape(path[1])), posted=day(posted)))
        return kept(ads)

    def read(self, web, found):
        page = web.text(found["url"])
        body = re.search(r'itemprop="description"[^>]*>(.*?)(?:<[^>]*social-apply-button-container|<[^>]*id="footerRowTop"|</body>)', page, re.S)
        if not body:
            raise Unreadable(f"{self.name}'s job page has changed")
        text = rules.text_of(body[1])
        return {"text": text, "terms": terms(text)}


class Eightfold(Source):
    """Careers sites run on Eightfold (Vale, Fluor)."""

    def __init__(self, id, name, host, domain, complete=True):
        super().__init__(id, name, f"https://{host}/careers?query=mechanical&location=Sudbury%2C%20ON%2C%20Canada")
        self.host, self.domain, self.complete = host, domain, complete

    def search(self, web):
        ads = {}
        for words in ("mechanical engineer", "mechanical designer"):
            data = web.json(f"https://{self.host}/api/apply/v2/jobs?" + urlencode(
                {"domain": self.domain, "start": 0, "num": 10, "query": words, "location": "Sudbury, ON, Canada", "sort_by": "relevance"}, quote_via=quote))
            if not isinstance(data.get("positions"), list):
                raise Unreadable(f"{self.name}'s job list has changed")
            for job in data["positions"]:
                found = ad(job.get("name") or "", self.name, job.get("locations") or [job.get("location") or ""],
                           job.get("canonicalPositionUrl") or f"https://{self.host}/careers/job/{job.get('id')}", ref=str(job.get("id") or ""),
                           posted=datetime.fromtimestamp(job["t_create"], timezone.utc).strftime("%Y-%m-%d") if job.get("t_create") else "")
                if found:
                    ads[found["url"]] = found
        return list(ads.values())

    def read(self, web, found):
        text = rules.text_of(web.json(f"https://{self.host}/api/apply/v2/jobs/{found['ref']}?domain={self.domain}").get("job_description"))
        return {"text": text, "terms": terms(text)}


class DirectEmployers(Source):
    """The .jobs careers sites (AECOM, Stantec), which share one search service."""

    def __init__(self, id, name, host):
        super().__init__(id, name, f"https://{host}/jobs/?q=mechanical&location=sudbury")
        self.host = host

    def search(self, web):
        data = web.json("https://prod-search-api.jobsyn.org/api/v1/solr/search?q=mechanical&location=sudbury&page=1", headers={"x-origin": self.host})
        if not isinstance(data.get("jobs"), list):
            raise Unreadable(f"{self.name}'s job list has changed")
        ads = []
        for job in data["jobs"]:
            text = rules.text_of((job.get("description") or "").replace("**", ""))
            ads.append(ad(job.get("title_exact") or "", self.name, job.get("location_exact") or "", f"https://{self.host}/sudbury-on/{job.get('title_slug') or 'job'}/{job.get('guid')}/job/",
                          posted=day(job.get("date_new")), text=text, terms=terms(text)))
        return kept(ads)


class WordPress(Source):
    """Careers sites that publish their job posts as WordPress data (J.L. Richards, MacLean, Technica)."""

    def __init__(self, id, name, home, feed):
        super().__init__(id, name, home)
        self.feed = feed

    def search(self, web):
        posts = web.json(self.feed)
        if not isinstance(posts, list):
            raise Unreadable(f"{self.name}'s job list has changed")
        ads = []
        for post in posts:
            text = rules.text_of(post["content"]["rendered"])
            ads.append(ad(post["title"]["rendered"], self.name, offices(text), post["link"], posted=day(post.get("date")), text=text, terms=terms(text)))
        return kept(ads)


def offices(text):
    """The towns an ad offers the job in, as in "performed from our Collingwood, Owen Sound, Sudbury or Cambridge offices"."""
    name = r"[A-Z][\w.'-]*(?: [A-Z][\w.'-]*)*"
    for line in re.split(r"\n|(?<=[a-z])[.!]\s", text):
        if re.search(r"(?i)\boffices?\b|\blocation\b|\bbased\b|\bperformed\b", line) and not re.search(r"(?i)\bfacilities\b|\bwe operate\b", line):
            for towns in re.findall(rf"(?:\bour|\bin|\bat|\bfrom|[Ll]ocations?:?|LOCATION:?)\s+({name}(?:(?:, (?:and |or )?| and | or )(?:our )?{name})*)", line):
                towns = [f"{town.strip()}, ON" for town in re.split(r", (?:and |or )?| and | or ", towns) if town.strip() not in ("", "Ontario", "ON", "Canada")]
                if any(rules.place(town) for town in towns):
                    return towns
    return []


class Glencore(Source):
    def search(self, web):
        data = web.json("https://www.glencore.com/.rest/api/v2/careers/?locale=en&country=Canada&sortBy=&offset=0&limit=200&searchCriteria=%7B%7D&keyword=mechanical")
        if not isinstance(data.get("data"), list):
            raise Unreadable("Glencore's job list has changed")
        ads = []
        for job in data["data"]:
            text = rules.text_of(job.get("description"))
            # Some posts leave the town blank and only name the operation, "SUDBURY INTEGRATED NICKEL OPERATIONS (INO)".
            where = f"{job.get('city') or ''}, {job.get('region') or ''}"
            where = where if rules.place(where) else " ".join([job.get("locationTitle") or "", *(job.get("highlights") or [])])
            closes = job.get("endDate") and datetime.fromisoformat(job["endDate"]) + timedelta(hours=2)  # stored as midnight in Switzerland
            ads.append(ad(job.get("title") or "", "Glencore", where, "https://www.glencore.com/en/careers/jobs/" + quote(job.get("jobId") or ""),
                          posted=day(job.get("startDate")), closes=closes.strftime("%Y-%m-%d") if closes else "", text=text, terms=terms(text)))
        return kept({found["url"]: found for found in kept(ads)}.values())


class Cima(Source):
    def search(self, web):
        page = web.text("https://www.cima.ca/en/careers/?query=mechanical")
        if 'class="jobLine"' not in page:
            raise Unreadable("CIMA+'s job list has changed")
        ads = []
        for row in re.findall(r'<ul class="jobLine">(.*?)</ul>', page, re.S):
            cells = [rules.text_of(cell) for cell in re.findall(r"<li\b[^>]*>(.*?)</li>", row, re.S)]
            link = re.search(r'href="([^"]*post-detail[^"]*)"', row)
            if link and len(cells) >= 5:
                ads.append(ad(cells[0], self.name, cells[1], urljoin("https://www.cima.ca", html.unescape(link[1])), posted=day(cells[4])))
        return kept(ads)

    def read(self, web, found):
        text = rules.text_of(web.text(found["url"]))
        start = text.find("Reference number:")
        if start < 0:
            raise Unreadable("CIMA+'s job page has changed")
        return {"text": text[start:], "terms": terms(text[start:])}


class BambooHR(Source):
    """Careers sites run on BambooHR (BESTECH)."""

    def __init__(self, id, name, host):
        super().__init__(id, name, f"https://{host}/careers")

    def search(self, web):
        jobs = web.json(self.home + "/list").get("result")
        if not isinstance(jobs, list):
            raise Unreadable(f"{self.name}'s job list has changed")
        return kept(ad(job.get("jobOpeningName") or "", self.name, ", ".join(filter(None, [(job.get("location") or {}).get(part) for part in ("city", "state")])),
                       f"{self.home}/{job.get('id')}") for job in jobs)

    def read(self, web, found):
        job = (web.json(found["url"] + "/detail").get("result") or {}).get("jobOpening")
        if not job:
            raise Unreadable(f"{self.name}'s job page has changed")
        text = rules.text_of(job.get("description"))
        return {"text": text, "terms": terms(text), "posted": day(job.get("datePosted")), "pay": rules.pay(job.get("compensation"), shown_as_pay=True)}


class JazzHR(Source):
    """Careers sites run on JazzHR (TULLOCH)."""

    def search(self, web):
        page = web.text(self.home)
        if "list-group" not in page:
            raise Unreadable(f"{self.name}'s job list has changed")
        ads = []
        for item in re.findall(r'<li class="list-group-item">(.*?)</ul>', page, re.S):
            link = re.search(r'<a href="([^"]+)">(.*?)</a>', item, re.S)
            where = rules.text_of((re.search(r"fa-map-marker[^>]*></i>(.*?)</li>", item, re.S) or ["", ""])[1])
            ads.append(link and ad(link[2], self.name, where, html.unescape(link[1])))
        return kept(ads)

    def read(self, web, found):
        return job_posting(web.text(found["url"]))


SOURCES = [
    JobsInTheNorth("jobsinthenorth", "Jobs in the North", "https://www.jobsinthenorth.ca/jobs/?search=mechanical"),
    Talent("talent", "Talent.com", "https://ca.talent.com/jobs/k-mechanical-engineer-l-greater-sudbury-on"),
    JobBank("jobbank", "Job Bank", "https://www.jobbank.gc.ca/jobsearch/jobsearch?searchstring=mechanical&mid=22420&d=100&sort=D"),
    Trabajo("trabajo", "Trabajo", "https://ca.trabajo.org/jobs-mechanical+engineer/greater+sudbury"),
    DirectEmployers("aecom", "AECOM", "aecom.jobs"),
    BambooHR("bestech", "BESTECH", "bestech.bamboohr.com"),
    Cima("cima", "CIMA+", "https://www.cima.ca/en/careers/?query=mechanical"),
    Oracle("exp", "EXP", "elcn.fa.us2.oraclecloud.com", "CX"),
    # Fluor hires contractors for Sudbury through its staffing company, whose ads aren't on Fluor's own site.
    Eightfold("fluor", "Fluor", "careers.fluor.com", "fluor.com", complete=False),
    Glencore("glencore", "Glencore", "https://www.glencore.com/en/careers/jobs"),
    SuccessFactors("hatch", "Hatch", "jobs.hatch.com"),
    WordPress("jlrichards", "J.L. Richards", "https://www.jlrichards.ca/careers/", "https://www.jlrichards.ca/wp-json/wp/v2/career?per_page=100"),
    SuccessFactors("komatsu", "Komatsu", "komatsu.jobs"),
    WordPress("maclean", "MacLean Engineering", "https://macleanengineering.com/careers/", "https://macleanengineering.com/wp-json/wp/v2/job-listings?per_page=100"),
    DirectEmployers("stantec", "Stantec", "stantec.jobs"),
    WordPress("technica", "Technica Mining", "https://technicamining.com/careers/", "https://technicamining.com/wp-json/wp/v2/career-opportunities?per_page=100"),
    JazzHR("tulloch", "TULLOCH", "https://tullochengineering.applytojob.com/apply"),
    Eightfold("vale", "Vale", "vale.eightfold.ai", "vale.com"),
    Oracle("wsp", "WSP", "emit.fa.ca3.oraclecloud.com", "CX_2001"),
]

# Big sites that don't let a program search them. The board links to a search on each instead, and reads the job alerts that
# two of them email (see alerts.py).
SEARCH_YOURSELF = {
    "Indeed": "https://ca.indeed.com/jobs?" + urlencode({"q": "mechanical (engineer or designer)", "l": "Greater Sudbury, ON", "radius": 100, "sort": "date"}),
    "LinkedIn": "https://www.linkedin.com/jobs/search/?" + urlencode({"keywords": "mechanical engineer OR mechanical designer", "location": "Greater Sudbury, Ontario, Canada", "sortBy": "DD"}),
    "Workopolis": "https://www.workopolis.com/search?" + urlencode({"q": "mechanical", "l": "Greater Sudbury, ON"}),
}


class Alerts(Source):
    """Job alert emails from a site in SEARCH_YOURSELF. Each names a job once, when it's new, and nothing tells when it closes."""
    own = complete = False
    keeps = timedelta(days=21)


ALERTS = [Alerts("indeed", "Indeed alert emails", SEARCH_YOURSELF["Indeed"]), Alerts("linkedin", "LinkedIn alert emails", SEARCH_YOURSELF["LinkedIn"])]
