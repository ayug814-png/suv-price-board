"""Draws the board, jobs.html, from the last search. site/worker.js serves it, and expects a plain <body> tag."""
import html
from datetime import datetime, timedelta

from . import rules
from .search import HERE, KEEP_SKIPPED, when
from .sources import ALERTS, SEARCH_YOURSELF, SOURCES

EVERY = 4  # hours between searches; site/wrangler.toml and .github/workflows/jobs.yml start them
MIN = f"${rules.MIN_PAY:,}"
# Why a job in an alert email isn't on the board (see _skipped() in search.py). The list starts with the closest misses.
WHY = {"unread": "Couldn't be read from the email", "years": f"Asks for {rules.MAX_YEARS} or more years of experience", "pay": f"Pays less than {MIN}", "closed": "Has closed",
       "own": "Not on the employer's own site under this title", "copy": "A copy of another ad", "title": "Another kind of job", "place": "Not in the Sudbury area",
       "both": "Another kind of job, and not in the Sudbury area"}


def render(state, now):
    board, searched = state["board"], when(state["searched"])
    sections = "\n".join(_section(number, title, [job for job in board["show"] if job["section"] == number], now) for number, title in rules.SECTIONS.items())
    count = len(board["show"])
    new = sum(job["new"] for job in board["show"])
    after = searched.replace(minute=0, second=0, microsecond=0) + timedelta(hours=EVERY - searched.hour % EVERY)
    return f"""<!doctype html>
<html lang="en" data-searched="{state["searched"]}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Sudbury Job Board</title>
<style>{STYLE}</style>
</head>
<body>
<div class="wrap">
<header>
<h1>Sudbury Job Board</h1>
<p class="sub"><strong><span id="count">{count}</span> {plural(count, "job")}</strong>{f", {new} new" if new else ""}. Last search {moment(searched)}, next one around {clock(after)}</p>
<p class="banner" id="late" role="status" hidden></p>
{_problems(state)}<label class="filter"><input type="checkbox" id="whole"> Only jobs whose whole pay range is {MIN} or more</label>
</header>
<main>
{sections}
{_maybe(board["maybe"], now)}
{_skipped(board["skipped"])}
<p class="note">{_left_out(board)}</p>
</main>
<section class="yourself">
<h2>Check these yourself</h2>
<p>These sites don't let a program search them. Each link opens the same search there. {_mailed(state)}</p>
<p class="buttons">{" ".join(f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(name)}</a>' for name, url in SEARCH_YOURSELF.items())}</p>
</section>
<footer>
<details>
<summary>Where the jobs come from</summary>
<ul class="sources">
{_sources(state)}
<!--latest email-->
</ul>
</details>
<details>
<summary>How jobs are picked</summary>
<ul>
<li>Engineer jobs that ask for {rules.MAX_YEARS} or more years of experience are left out. A range counts by its low end, so 8–15 years stays.</li>
<li>Jobs are left out when even the top of their pay range is under {MIN}. Hourly pay is compared at {rules.HOURS_A_YEAR:,} hours a year.</li>
<li>Pay marked “Estimate” wasn't in the ad. It's the middle of what earlier posts paid for the same kind of job: that employer's own posts first, then everyone's.</li>
<li>One job often has several ads. They're shown as one, with the employer's own ad first.</li>
<li>Jobs from alert emails stay for three weeks after the email, since nothing tells when they close.</li>
</ul>
</details>
</footer>
</div>
<script>{SCRIPT}</script>
</body>
</html>
"""


def _section(number, title, jobs, now):
    return f"""<section class="group">
<h2><span class="number">{number}</span> {title} <span class="count">{len(jobs)}</span></h2>
<ul class="jobs">
{"".join(_job(job, now) for job in jobs)}</ul>
<p class="none"{" hidden" if jobs else ""}>No matching jobs right now.</p>
</section>"""


def _maybe(jobs, now):
    if not jobs:
        return ""
    return f"""<details class="group folded">
<summary>Probably under {MIN} <span class="count">{len(jobs)}</span></summary>
<p class="none">These ads don't give the pay. Going by the job's level or by earlier posts, it's likely too low.</p>
<ul class="jobs">
{"".join(_job(job, now) for job in jobs)}</ul>
</details>"""


def _skipped(jobs):
    if not jobs:
        return ""
    rows = "".join(f"""<li class="job skipped">
<div class="what">
<h3>{_link(job["url"], rules.text_of(job["title"]) or "Open this job")}</h3>
<p class="facts">{" · ".join(escape(rules.text_of(part)) for part in (job["employer"], job["where"].removesuffix(", Canada")) if part)}</p>
</div>
<p>{WHY[job["why"]]}</p>
</li>
""" for job in sorted(jobs, key=lambda job: list(WHY).index(job["why"])))
    return f"""<details class="group folded">
<summary>Skipped from alert emails <span class="count">{len(jobs)}</span></summary>
<p class="none">Jobs in the Indeed and LinkedIn emails of the last {KEEP_SKIPPED.days} days that aren't on the board, and why.</p>
<ul class="jobs">
{rows}</ul>
</details>"""


def _job(job, now):
    first, *copies = job["links"]
    whole = bool(job["pay"]) and rules.pay_verdict(job["pay"]) == "all"
    tags = [("new", "New")] * job["new"] + [("", job["terms"])] * bool(job["terms"]) + [("low", f"Starts below {MIN}")] * bool(job["pay"] and not whole)
    facts = [f"Posted {date(job['posted'], now)}" if job["posted"] else "", f"<strong>Closes {date(job['closes'], now)}</strong>" if job["closes"] else "",
             "Also on " + ", ".join(_link(link["url"], link["name"]) for link in copies) if copies else ""]
    others = job["also"] if len(job["also"]) <= 4 else [*job["also"][:3], f"{len(job['also']) - 3} more"]
    town = escape(job["place"]) + (f" <small>or {escape(', '.join(others))}</small>" if others else "")
    asked = escape(job["experience"]["text"]) if job["experience"] else "Not stated" if job["read"] else "See the ad"
    return f"""<li class="job{"" if whole else " part"}">
<div class="what">
<h3>{_link(first["url"], job["title"])}</h3>
<p class="employer">{escape(job["employer"])}{"".join(f' <span class="tag {kind}">{escape(text)}</span>' for kind, text in tags)}</p>
<p class="facts">{" · ".join(filter(None, facts))}</p>
</div>
<dl>
<div><dt>Experience</dt><dd>{asked}</dd></div>
<div><dt>Pay</dt><dd>{_pay(job)}</dd></div>
<div><dt>Location</dt><dd>{town}</dd></div>
</dl>
</li>
"""


def _pay(job):
    if job["pay"]:
        if job["pay"]["unit"] == "year":
            return escape(job["pay"]["text"])
        low, high = (value and round(value, -3) for value in rules.yearly(job["pay"]))
        return f"{escape(job['pay']['text'])} <small>about {rules.pay_text({'low': low, 'high': high, 'unit': 'year'})}</small>"
    if job["guess"]:
        guess = job["guess"]
        return f"<em>Estimate:</em> {rules.pay_text({**guess, 'unit': 'year'}).removesuffix(' a year')} <small>a year, from {escape(guess['from'])}</small>"
    return "Not posted <small>and no earlier post to go by</small>"


def _left_out(board):
    reasons = [(board["years"], f"{plural(board['years'], 'asks', 'ask')} for {rules.MAX_YEARS} or more years of experience"),
               (board["pay"], f"{plural(board['pay'], 'pays', 'pay')} less than {MIN}"), (board["closed"], f"{plural(board['closed'], 'has', 'have')} closed")]
    reasons = [f"{count} {reason}" for count, reason in reasons if count]
    return f"Left out: {', '.join(reasons)}." if reasons else "No matching titles were left out."


def _problems(state):
    down = [source.name for source in [*SOURCES, *ALERTS] if source.id in state["problems"]]
    if not down:
        return ""
    names = down[0] if len(down) == 1 else f"{', '.join(down[:-1])} and {down[-1]}"
    return f'<p class="banner" role="status">Couldn\'t read {escape(names)} this time. More under “Where the jobs come from”.</p>\n'


def _sources(state):
    lines = []
    for source in [*SOURCES, *ALERTS]:
        last, problem = state["lists"].get(source.id), state["problems"].get(source.id)
        if source in ALERTS and source.id not in state.get("mailed", {}):
            continue  # they aren't set up yet
        if problem and source in ALERTS:
            status = f"some couldn't be read ({escape(problem['why'])})"
        elif problem:
            status = f"couldn't be read since {moment(when(problem['since']))} ({escape(problem['why'])})" + (f"; last read {moment(when(last['at']))}" if last else "")
        else:
            count = len(last["ads"]) if last else 0
            status = f"{count or 'no'} matching {plural(count, 'ad')}"
        lines.append(f'<li{" class=bad" if problem else ""}>{_link(source.home, source.name)}: {status}</li>')
    return "\n".join(lines)


def _mailed(state):
    """What became of the job alerts that these sites email."""
    came = [f"{name} on {date(when(at).astimezone(HERE).strftime('%Y-%m-%d'), when(state['searched']))}"
            for name, at in ((source.name.removesuffix(" alert emails"), state.get("mailed", {}).get(source.id)) for source in ALERTS) if at]
    if not came:
        return "Jobs from their alert emails show above once those are set up."
    return f"Jobs from their alert emails show above. Last email: {', '.join(came)}."


def _link(url, text):
    if not url.startswith(("https://", "http://")):  # never a javascript: address from someone's ad
        return escape(text)
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(text)}</a>'


def escape(text):
    return html.escape(str(text))


def plural(count, one, many=None):
    return one if count == 1 else many or one + "s"


def date(text, now):
    day = datetime.strptime(text, "%Y-%m-%d")
    return f"{day:%b} {day.day}" + (f", {day.year}" if day.year != now.astimezone(HERE).year else "")


def clock(moment_):
    local = moment_.astimezone(HERE)
    minutes = f":{local.minute:02}" if local.minute else ""
    return f"{local.hour % 12 or 12}{minutes} {'a' if local.hour < 12 else 'p'}.m."


def moment(moment_):
    local = moment_.astimezone(HERE)
    return f"{local:%b} {local.day} at {clock(moment_)}"


STYLE = """
:root { --bg: #f5f6f8; --panel: #fff; --ink: #14181f; --muted: #5a6370; --line: #dfe3e8; --accent: #0a58ca;
  --new-bg: #d9f2e1; --new: #14622f; --low-bg: #fdecc8; --low: #7a4b00; --tag-bg: #e8ebf0; --warn: #fff4d9; color-scheme: light; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #0f1115; --panel: #171a20; --ink: #e8eaee; --muted: #a3abb7; --line: #2a2f38; --accent: #8ab9ff;
    --new-bg: #143d24; --new: #a5e5bc; --low-bg: #45320c; --low: #ffd88a; --tag-bg: #2a2f38; --warn: #3a2f12; color-scheme: dark; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink); font: 16px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
.wrap { max-width: 1060px; margin: 0 auto; padding: 24px 20px 56px; }
h1 { font-size: 26px; line-height: 1.2; margin: 0 0 4px; }
h2 { font-size: 18px; margin: 0; }
h3 { font-size: 16px; line-height: 1.35; margin: 0; }
p, ul, dl, dd { margin: 0; padding: 0; }
a { color: var(--accent); }
small { font-size: 13px; color: var(--muted); }
.sub, .note, .none, .facts, .yourself p { color: var(--muted); }
.sub strong { color: var(--ink); }
.banner { margin-top: 12px; padding: 10px 14px; border-radius: 8px; background: var(--warn); }
.filter { display: inline-flex; gap: 8px; align-items: center; margin-top: 14px; padding: 4px 0; cursor: pointer; }
.filter input { width: 18px; height: 18px; margin: 0; accent-color: var(--accent); }
.group { margin-top: 26px; }
.group h2, .folded summary { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.number { display: inline-grid; place-items: center; width: 26px; height: 26px; border-radius: 50%; background: var(--ink); color: var(--bg); font-size: 14px; }
.count { color: var(--muted); font-weight: 400; font-size: 15px; }
.jobs { list-style: none; background: var(--panel); border: 1px solid var(--line); border-radius: 12px; overflow: hidden; }
.jobs:empty { display: none; }
.job { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, 1.5fr); gap: 6px 28px; padding: 15px 18px; }
.job + .job { border-top: 1px solid var(--line); }
.job h3 a { text-decoration: none; }
.job h3 a:hover, .job h3 a:focus-visible { text-decoration: underline; }
.employer { margin-top: 2px; }
.facts { margin-top: 3px; font-size: 13px; }
.facts a { color: inherit; }
.facts strong { color: var(--ink); font-weight: 600; }
.tag { display: inline-block; margin-left: 4px; padding: 1px 8px; border-radius: 999px; background: var(--tag-bg); font-size: 12px; font-weight: 600; white-space: nowrap; }
.tag.new { background: var(--new-bg); color: var(--new); }
.tag.low { background: var(--low-bg); color: var(--low); }
dl { display: grid; grid-template-columns: minmax(0, .8fr) minmax(0, 1.35fr) minmax(0, .95fr); gap: 0 20px; }
dt { font-size: 12px; color: var(--muted); }
dd { font-size: 15px; }
dd small { display: block; }
.skipped { align-items: baseline; padding-top: 10px; padding-bottom: 10px; font-size: 15px; }
.whole-only .part { display: none; }
.whole-only .job.part + .job:not(.part) { border-top: 0; }
.whole-only .job:not(.part) ~ .job:not(.part) { border-top: 1px solid var(--line); }
.none { padding: 2px 0; }
.note { margin-top: 18px; }
.yourself { margin-top: 30px; }
.buttons { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 10px; }
.buttons a { padding: 9px 16px; border: 1px solid var(--line); border-radius: 8px; background: var(--panel); font-weight: 600; text-decoration: none; }
.buttons a:hover { border-color: var(--accent); }
footer { margin-top: 26px; border-top: 1px solid var(--line); padding-top: 14px; font-size: 14px; }
footer details + details { margin-top: 8px; }
summary { cursor: pointer; font-weight: 600; }
.folded summary { font-size: 16px; }
.folded summary::before { content: "\\25B8"; color: var(--muted); }
.folded[open] summary::before { content: "\\25BE"; }
.folded summary { list-style: none; }
.folded summary::-webkit-details-marker { display: none; }
.folded .none { margin-bottom: 10px; }
footer ul { margin: 8px 0 14px; padding-left: 20px; }
footer li { margin: 4px 0; }
.bad { color: var(--low); }
a:focus-visible, summary:focus-visible, input:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 4px; }
@media (max-width: 760px) {
  .wrap { padding: 18px 14px 64px; }
  .job { grid-template-columns: minmax(0, 1fr); padding: 14px; }
  dl { grid-template-columns: minmax(0, 1fr); gap: 3px; margin-top: 4px; }
  dl div { display: grid; grid-template-columns: 84px minmax(0, 1fr); align-items: baseline; }
  .tag:first-of-type { margin-left: 2px; }
}
"""

# Remembers the checkbox, keeps the counts right, and says so when the searches have stopped.
SCRIPT = """
const whole = document.getElementById("whole");
function show() {
  document.body.classList.toggle("whole-only", whole.checked);
  let all = 0;
  for (const group of document.querySelectorAll("section.group")) {
    const count = group.querySelectorAll(whole.checked ? ".job:not(.part)" : ".job").length;
    group.querySelector(".count").textContent = count;
    group.querySelector(".none").hidden = count > 0;
    group.querySelector(".jobs").hidden = count === 0;
    all += count;
  }
  document.getElementById("count").textContent = all;
}
try { whole.checked = localStorage.getItem("whole") === "1"; } catch (e) {}
whole.addEventListener("change", () => { try { localStorage.setItem("whole", whole.checked ? "1" : "0"); } catch (e) {} show(); });
show();
const hours = (Date.now() - Date.parse(document.documentElement.dataset.searched)) / 36e5;
if (hours > 9) {
  const late = document.getElementById("late");
  late.textContent = `The last search ran ${Math.round(hours)} hours ago, so this list may be out of date.`;
  late.hidden = false;
}
"""
