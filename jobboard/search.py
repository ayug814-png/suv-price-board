"""One search: collect the ads from every site, put each job together from its ads, and apply the rules.

Everything it learns stays in `state` (data/jobs_state.json, kept in the website's storage between searches):
    searched  when the last search ran
    lists     each site's last list of ads, so a site that's down for a while doesn't empty the board; for the alert emails, also
              the jobs that were "skipped", since their title or place isn't what the board is for
    mailed    when the last job alert email from each site was sent
    problems  the sites the last search couldn't read, and why
    read      the ads that have been read in full, so they aren't fetched again every four hours
    seen      when each job was first found, for the "New" mark
    pay       the pay in every post so far, for guessing it when an ad doesn't say
"""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from . import rules
from .sources import ALERTS, SOURCES, ad, kept
from .web import Blocked, Failed, Gone, host_of

HERE = ZoneInfo("America/Toronto")  # Sudbury's time zone
KEEP_LISTS = timedelta(days=3)  # how long a site's last list stands in for it while it can't be read
KEEP_SKIPPED = timedelta(days=7)  # how long the page lists a job from an alert email that isn't on the board, with the reason
READ_AGAIN = timedelta(hours=20)  # an ad is read again after this long, in case it changed
NEW_FOR = timedelta(hours=24)  # how long a job is marked as new
TOO_OLD = timedelta(days=90)  # job sites keep some ads for years; employers' own sites have no limit
FORGET = timedelta(days=730)
REWORDED = 1800  # characters: some sites post short rewrites of other sites' ads under made-up titles

# Employers' names as ads write them (a pattern for the plain text), and as the board shows them.
EMPLOYERS = [
    (r"\baecom\b", "AECOM"), (r"\bagilus\b", "Agilus (recruiter)"), (r"\batkins ?realis\b|\bsnc[- ]lavalin\b", "AtkinsRéalis"), (r"\bbba\b", "BBA"),
    (r"\bbestech\b", "BESTECH"), (r"\bcima\b", "CIMA+"), (r"^exp\b|\bexp (?:services|global)\b", "EXP"), (r"\bfluor\b|\btrs staffing\b", "Fluor"),
    (r"\bglencore\b", "Glencore"), (r"\bhatch\b", "Hatch"), (r"\bj ?l ?richards\b|\bjlr\b", "J.L. Richards"), (r"\bkomatsu\b", "Komatsu"),
    (r"\bmaclean\b", "MacLean Engineering"), (r"\bslr\b", "SLR Consulting"), (r"\bstantec\b", "Stantec"), (r"\btechnica\b", "Technica Mining"),
    (r"\btulloch\b", "TULLOCH"), (r"\bvale\b", "Vale"), (r"\bworley\b", "Worley"), (r"\bwsp\b", "WSP"),
]
JOB_SITES = r"^(?:careermine|jobleads|jobillico|indeed|talent(?:\.com)?|careerbeacon|eluta|confidential|jobs in .*|)$"  # shown as the "employer" of some ads


def search(state, web, now, log=print, mail=()):
    """Search every site once. Updates `state` and returns the jobs for the board (see board()).

    mail: the job alert emails that came in since the last search, as alerts.read() gives them."""
    lists, before = state.setdefault("lists", {}), state.get("problems", {})
    state["problems"] = {}
    with ThreadPoolExecutor(len(SOURCES)) as pool:
        for source, ads, why in pool.map(lambda source: _search_one(source, web), SOURCES):
            if why:
                state["problems"][source.id] = {"why": why, "since": before.get(source.id, {}).get("since", stamp(now))}
            else:
                lists[source.id] = _list_now(source, ads, lists, now)
            log(f"{source.name}: {why or f'{len(ads)} matching ads'}")
    if len(state["problems"]) == len(SOURCES):
        raise Failed("no site could be read, so the board stays as it was")
    for source in ALERTS:
        emails = [email for email in mail if email["site"] == source.id]
        new = {job["url"]: {**job, "seen": stamp(now)} for email in emails for job in email["jobs"] or []}
        # Jobs that were skipped earlier are tried again, since the rules may have changed: an alert names a job only once.
        listed = {**{job["url"]: job for job in lists.get(source.id, {}).get("skipped", []) if now - when(job["seen"]) <= KEEP_SKIPPED}, **new}
        fits = {url: ad(**job) for url, job in listed.items()}
        ads = kept(fits.values())
        lists[source.id] = {**_list_now(source, ads, lists, now), "skipped": [job for url, job in listed.items() if not fits[url]]}
        if emails:
            state.setdefault("mailed", {})[source.id] = stamp(max(email["sent"] for email in emails))
        if any(email["jobs"] is None for email in emails):
            state["problems"][source.id] = {"why": "an email has a layout this program doesn't know", "since": before.get(source.id, {}).get("since", stamp(now))}
        unreadable = source.id in state["problems"] or not all(job["title"] for job in new.values())
        log(f"{source.name}: {len(emails)} new with {len(new)} jobs, {len(ads)} matching ads{', some unreadable' if unreadable else ''}")
    first_search = not state.get("searched")
    state["searched"] = stamp(now)

    current = [source for source in [*SOURCES, *ALERTS] if source.id in lists and now - when(lists[source.id]["at"]) <= KEEP_LISTS]
    complete = {employer(source.name)[0] for source in current if source.own and source.complete}
    jobs, skipped = combine([(source, found) for source in current for found in lists[source.id]["ads"]], complete)
    with ThreadPoolExecutor(12) as pool:
        jobs = [job for job, still_open in zip(jobs, pool.map(lambda job: _read(job, state, web, now), jobs)) if still_open]
    jobs, copies = drop_copies(jobs, complete)
    for job in jobs:
        describe(job)
    listed = [job for job in jobs if job["own"] or not job["posted"] or now.astimezone(HERE).date() - datetime.strptime(job["posted"], "%Y-%m-%d").date() <= TOO_OLD]
    log(f"{len(listed)} jobs; left out {skipped + copies + len(jobs) - len(listed)} ads that were closed, old, or copies of these")
    for job in listed:
        _remember(job, state, now, first_search)
    _forget(state, now)
    return {**board(listed, state, now), "skipped": _skipped(listed, state, complete, now)}


def _list_now(source, ads, lists, now):
    """The source's list after this search: the ads it showed, and earlier ones that it may still have."""
    shown = {found["url"] for found in ads}
    earlier = [found for found in lists.get(source.id, {}).get("ads", []) if source.keeps and found["url"] not in shown and now - when(found["seen"]) <= source.keeps]
    return {"at": stamp(now), "ads": [{**found, "seen": stamp(now)} for found in ads] + earlier}


def _search_one(source, web):
    try:
        return source, source.search(web), None
    except (Blocked, Failed) as e:
        return source, [], str(e)
    except Exception as e:  # the site sent something this program doesn't expect
        return source, [], f"{source.name}'s list couldn't be read ({type(e).__name__})"


# --- Putting each job together ----------------------------------------------------------------------------------------

def employer(name):
    """(a key that's the same however an ad writes the name, the name to show)"""
    text = re.sub(r"[^a-z0-9& -]", "", rules.plain(name).replace("+", " "))
    for pattern, shown in EMPLOYERS:
        if re.search(pattern, text):
            return rules.plain(shown), shown
    key = " ".join(word for word in re.split(r"[^a-z0-9]+", text) if word not in ("inc", "ltd", "limited", "corp", "corporation", "co", "company", "canada", "group", "the", "of", "and", ""))
    return key, name


# Words in a title that say nothing about which job it is.
_FILLER = {"a", "an", "and", "at", "for", "in", "of", "the", "ontario", "on", "canada", "full", "time", "permanent", "contract", "temporary", "hybrid", "remote",
           *(word for name in rules.PLACES for word in re.findall(r"[a-z0-9]+", name))}


def title_words(title):
    """What tells one title from another, whatever the order, punctuation or town."""
    text = rules.plain(title)
    for short, word in (("sr", "senior"), ("jr", "junior"), ("int", "intermediate")):
        text = re.sub(rf"\b{short}\b", word, text)
    return frozenset({re.sub(r"^(engineer|designer)s$", r"\1", word) for word in re.findall(r"[a-z0-9]+", text)} - _FILLER)


def combine(ads, complete):
    """Group the ads, a list of (source, ad), by job. Returns (jobs, how many ads were skipped).

    complete: the employers whose own site lists all their jobs. When a job site has another ad of theirs, it's skipped: the job
    is closed, or it's a rewrite of one that's already here."""
    jobs, skipped = [], 0
    for source, found in sorted(ads, key=lambda pair: _trust(*pair)):
        key, shown = employer(found["employer"])
        words = title_words(found["title"])
        job = next((job for job in jobs if job["employer_key"] == key and job["words"] == words and not (source.own and job["own"])), None)
        if job:
            job["ads"].append((source, found))
        elif key in complete and not source.own:
            skipped += 1
        else:
            jobs.append({"employer_key": key, "employer": shown, "words": words, "own": source.own, "section": rules.section(found["title"]), "ads": [(source, found)]})
    return jobs, skipped


def _trust(source, found):
    """The order in which ads are believed, and in which their links are preferred: the employer's own site first."""
    if source.own:
        return 0
    if source.id == "jobsinthenorth":  # links to the original ad
        return 3 if "indeed." in found["url"] else 1
    if source.id == "indeed":  # the link to a paid ad is only a search for it
        return 5 if "jk=" in found["url"] else 6
    return {"talent": 2, "jobbank": 4, "linkedin": 5, "trabajo": 7}.get(source.id, 8)


def _read(job, state, web, now):
    """Read a job's ads in full, most trusted first, until its pay and experience are both known (one ad is enough on the
    employer's own site). Returns False when none of its ads is there any more."""
    saved = state.setdefault("read", {})
    job["full"], still_there, enough = [], [], False
    for source, found in job["ads"]:
        details = {"text": found["text"]} if found.get("text") else saved.get(found["url"])
        # An ad that isn't on its site's list this time is checked at every search, since it may have been taken down.
        limit = READ_AGAIN if found["seen"] == state["searched"] else timedelta(hours=1)
        if not enough and not found.get("text") and (not details or now - when(details["at"]) > limit):
            try:
                details = saved[found["url"]] = {**source.read(web, found), "at": stamp(now)}
            except Gone:
                details = saved[found["url"]] = {"gone": True, "at": stamp(now)}
            except Exception:
                pass  # keep what an earlier search read, if anything
        details = details or {}
        if details.get("gone"):
            continue
        still_there.append((source, found))
        full = {**found, **{key: value for key, value in details.items() if value and key != "at"}}
        job["full"].append(full)
        text = full.get("text", "")
        enough = enough or bool(source.own and text or (len(text) > REWORDED and rules.experience(text) and (rules.pay(text) or full.get("pay"))))
    job["ads"] = still_there
    return bool(still_there)


def drop_copies(jobs, complete):
    """Leave out short rewrites of jobs that are here already. Returns (jobs, how many were left out)."""
    def reworded(job):
        return all(source.id == "trabajo" for source, _ in job["ads"]) and max(len(full.get("text", "")) for full in job["full"]) < REWORDED

    kept, same = [], {(job["employer_key"], job["words"]) for job in jobs}
    for job in jobs:
        if re.search(JOB_SITES, job["employer_key"]):  # the real employer is often named in the text: "EXP is seeking a ..."
            text = " ".join(full.get("text", "") for full in job["full"])
            named = re.search(r"\b([A-Z][\w&+.'-]*(?: [A-Z][\w&+.'-]*){0,4}) is (?:currently |actively )?(?:seeking|looking|hiring|recruiting)", text)
            job["employer_key"], job["employer"] = employer(named[1]) if named else ("", "Employer not named")
            if job["employer_key"] in complete or named and (job["employer_key"], job["words"]) in same:
                continue
        kept.append(job)
    rewrites = [job for job in kept if reworded(job)]
    kept = [job for job in kept if not reworded(job)]
    known = {(job["employer_key"], rules.kind(job["section"])) for job in kept}
    extra = {}
    for job in rewrites:
        if (job["employer_key"], rules.kind(job["section"])) not in known:
            place = (job["employer_key"], job["section"])
            if place not in extra or _length(job) > _length(extra[place]):
                extra[place] = job
    kept += extra.values()
    return kept, len(jobs) - len(kept)


def _length(job):
    return max(len(full.get("text", "")) for full in job["full"])


def describe(job):
    """Work out what the board shows about a job from its ads."""
    ads = job["full"]
    best = ads[0]
    job["title"], job["also"] = best["title"], best.get("also", [])
    job["place"] = next(filter(None, (rules.exact_place(full.get("text")) for full in ads)), best["place"])
    job["read"] = any(full.get("text") for full in ads)
    job["experience"] = next(filter(None, (rules.experience(full.get("text") or full.get("excerpt")) for full in ads)), None)
    job["pay"] = next(filter(None, (rules.pay(full.get("text")) or full.get("pay") or rules.pay(full.get("excerpt")) for full in ads)), None)
    job["terms"] = best.get("terms", "") if job["own"] else next(filter(None, (full.get("terms") for full in ads)), "")
    job["posted"] = best.get("posted", "") if job["own"] else max(full.get("posted", "") for full in ads)
    job["closes"] = next(filter(None, (full.get("closes") for full in ads)), "")
    job["level"] = rules.level(job["title"])
    links = {}
    for source, found in job["ads"]:
        links.setdefault(source.name if source.own else host_name(found["url"]), found["url"])
    job["links"] = [{"name": name, "url": url} for name, url in links.items()]
    job["key"] = "|".join([job["employer_key"], " ".join(sorted(job["words"]))])


def host_name(url):
    names = {"indeed": "Indeed", "linkedin": "LinkedIn", "careerbeacon": "CareerBeacon", "eluta": "Eluta", "talent": "Talent.com", "trabajo": "Trabajo", "jobbank": "Job Bank",
             "jobillico": "Jobillico", "agilus": "Agilus"}
    return next((name for part, name in names.items() if f"{part}." in host_of(url)), host_of(url))


# --- Remembering ------------------------------------------------------------------------------------------------------

def _remember(job, state, now, first_search):
    seen = state.setdefault("seen", {}).setdefault(job["key"], {"first": stamp(now), "old": first_search})
    seen["last"] = stamp(now)
    # In the very first search everything would be "new", so nothing is marked.
    job["new"] = not seen.get("old") and now - when(seen["first"]) < NEW_FOR
    job["first"] = seen["first"]
    if job["pay"]:
        low, high = rules.yearly(job["pay"])
        state.setdefault("pay", {})[job["key"]] = {"employer": job["employer_key"], "kind": rules.kind(job["section"]), "level": job["level"],
                                                   "low": low or high, "high": high or low, "last": stamp(now)}


def _forget(state, now):
    for name, limit in (("read", timedelta(days=7)), ("seen", FORGET), ("pay", FORGET)):
        state[name] = {key: value for key, value in state.get(name, {}).items() if now - when(value.get("last") or value["at"]) <= limit}


def guess_pay(job, earlier):
    """Guess a job's pay from earlier posts: the same job's, else this employer's for the same kind of job at the same level,
    else everyone's for that.

    Returns {"low", "high", "from"} in dollars a year, or None when no earlier post is close enough."""
    if same := earlier.get(job["key"]):
        return {"low": round(same["low"], -3), "high": round(same["high"], -3), "from": f"the same job's earlier post at {job['employer']}"}
    posts = [post for post in earlier.values() if post["kind"] == rules.kind(job["section"])]
    level = [post for post in posts if post["level"] == job["level"]]
    if not level and job["level"] in ("regular", "intermediate"):
        level = [post for post in posts if post["level"] in ("regular", "intermediate")]
    own = [post for post in level if post["employer"] == job["employer_key"]]
    pool = own or level
    if not pool:
        return None
    name = f"{'' if job['level'] == 'regular' else job['level'] + ' '}{rules.kind(job['section'])}"
    count = f"{len(pool)} earlier {job['employer'] + ' ' if own else ''}{name} post{'s' if len(pool) > 1 else ''}"
    return {"low": round(median(post["low"] for post in pool), -3), "high": round(median(post["high"] for post in pool), -3), "from": count}


# --- What goes on the board ---------------------------------------------------------------------------------------------

def verdict(job, now):
    """"show", "maybe" (no pay posted, and it's probably under MIN_PAY), or why the job is left out."""
    asked = job["experience"]
    if job["section"] in rules.EXPERIENCE_COUNTS and asked and not asked["optional"] and asked["low"] >= rules.MAX_YEARS:
        return "years"
    if job["pay"] and rules.pay_verdict(job["pay"]) == "under":
        return "pay"
    if job["closes"] and job["closes"] < now.astimezone(HERE).strftime("%Y-%m-%d"):
        return "closed"
    if not job["pay"] and (job["guess"]["high"] < rules.MIN_PAY if job["guess"] else job["level"] == "junior"):
        return "maybe"
    return "show"


def board(jobs, state, now):
    """The jobs to show, newest first, and how many were left out for each reason."""
    result = {"show": [], "maybe": [], "years": 0, "pay": 0, "closed": 0}
    for job in sorted(jobs, key=lambda job: (job["posted"] or job["first"][:10], job["first"]), reverse=True):
        job["guess"] = None if job["pay"] else guess_pay(job, state.get("pay", {}))
        job["outcome"] = outcome = verdict(job, now)
        if outcome in ("show", "maybe"):
            result[outcome].append({key: job[key] for key in ("key", "section", "title", "employer", "place", "also", "experience", "read", "pay", "guess", "level",
                                                               "terms", "posted", "closes", "new", "links")})
        else:
            result[outcome] += 1
    return result


def _skipped(jobs, state, complete, now):
    """The jobs in the last week's alert emails that aren't on the board, newest first, and why (see WHY in page.py)."""
    outcomes = {found["url"]: job["outcome"] for job in jobs for _, found in job["ads"]}
    result = []
    for source in ALERTS:
        for found in state["lists"][source.id]["ads"]:
            why = outcomes.get(found["url"]) or ("own" if employer(found["employer"])[0] in complete else "copy")
            result.append({**found, "where": found["place"], "town": "here", "why": why})
        for job in state["lists"][source.id]["skipped"]:
            town = "here" if rules.place(job["where"]) else rules.plain(job["where"]).split(",")[0]
            why = "unread" if not job["title"] else "place" if rules.section(job["title"]) else "title" if town == "here" else "both"
            result.append({**job, "town": town, "why": why})
    once = {}  # both sites can have a job, and one site can have it under several numbers
    for found in sorted(result, key=lambda found: found["seen"], reverse=True):
        if found["why"] not in ("show", "maybe") and now - when(found["seen"]) <= KEEP_SKIPPED:
            name = (employer(found["employer"])[0], title_words(found["title"]), found["town"]) if found["title"] else found["url"]
            once.setdefault(name, {key: found[key] for key in ("title", "employer", "where", "url", "why")})
    return list(once.values())


def stamp(moment):
    return moment.isoformat(timespec="seconds")


def when(text):
    return datetime.fromisoformat(text)
