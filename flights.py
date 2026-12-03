"""Search for the cheapest round trips on the flight board's route, day by day, and rebuild flights.html.

    python flights.py                # the hourly search (one per clock hour: skips itself if one already started)
    python flights.py --force        # search now anyway
    python flights.py --render-only  # rebuild flights.html from the saved results without searching

Settings are in flights.json (trip length: "stay_days"). The route can instead come from flights.local.json (on a PC) or the FLIGHT_ROUTE
secret the GitHub workflow passes in, e.g. "YUL Montreal, LHR London", to keep it out of the public code and logs.
How the search works is described in flightboard/scan.py.
"""
import argparse
import contextlib
import datetime
import json
import logging
import logging.handlers
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from flightboard import render  # noqa: E402
from flightboard.scan import VERSION, Scan, iso, parse, utc_now  # noqa: E402

DATA = ROOT / "data"
STATE = DATA / "flights_state.json"
BOARD = ROOT / "flights.html"
log = logging.getLogger("flightboard")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--force", action="store_true", help="search even if another search ran recently")
    parser.add_argument("--render-only", action="store_true", help="rebuild flights.html from saved results")
    parser.add_argument("--minutes", type=float, help="time limit for this search (default: max_minutes in flights.json)")
    args = parser.parse_args()
    DATA.mkdir(exist_ok=True)
    (ROOT / "logs").mkdir(exist_ok=True)
    _setup_logging()
    config = _load_config()
    if not config.get("from") or not config.get("to"):
        log.error("no route set: add from/to to flights.json or flights.local.json, or set FLIGHT_ROUTE")
        return 1
    with _single_instance(DATA / "flights.lock") as acquired:
        if not acquired:
            log.info("another flight search is still running; skipping this one")
            return 0
        try:
            return run(config, args)
        except Exception:
            log.exception("flight search failed")
            return 1


def run(config, args):
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    search = {"version": VERSION, "route": [config["from"]["code"], config["to"]["code"]], "stay": list(config["stay_days"])}
    if state and any(state.get(k) != v for k, v in search.items()):
        log.info("the saved results are for another route, trip length or version of the search; starting over")
        state = {}
    state.update(search)
    if args.render_only:
        if "board" not in state:
            log.error("no saved results yet; run a search first")
            return 1
        render.write(BOARD, state["board"], state, config, state.get("last_run", {}))
        log.info("flights.html rebuilt from saved results")
        return 0
    now = utc_now()
    last = (state.get("last_run") or {}).get("started")
    if last and not args.force:
        # The site starts a search on the hour and GitHub's fallback schedule a few minutes later (often much
        # later, or queued behind the first): one search per clock hour, and never two within a few minutes.
        same_hour = parse(last).replace(minute=0, second=0) == now.replace(minute=0, second=0)
        if same_hour or now - parse(last) < datetime.timedelta(minutes=config["skip_if_ran_within_minutes"]):
            log.info("a search already started at %s; skipping this one", last)
            return 0
    started = time.monotonic()
    minutes = args.minutes or config["max_minutes"]
    scan = Scan(config, state, now=now, deadline=started + minutes * 60)
    months = scan.run()
    next_hour = (now + datetime.timedelta(hours=1)).replace(minute=0, second=0)
    run_info = {
        "started": iso(now),
        "finished": iso(utc_now()),
        "next": iso(next_hour),
        "days": [scan.first_day, scan.last_day],  # the departure days airlines sell: from tomorrow to about 11 months out
        "seconds": round(time.monotonic() - started, 1),
        "requests": {"google": scan.google.requests},
        "counts": scan.counts,
        "problems": sorted(set(scan.problems)),
    }
    state["last_run"] = run_info
    state["board"] = months
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
    tmp.replace(STATE)
    render.write(BOARD, months, state, config, run_info)
    # Per month: days with their round trips / bookable days, and the cheapest round trip.
    shown = {m["month"]: (f"{sum(len(d['flights']) >= config['per_day'] for d in m['days'])}/{len(m['days'])}",
                          min((d["flights"][0]["price"] for d in m["days"] if d["flights"]), default=None)) for m in months}
    log.info("flight board updated in %.0fs (%s; %d Google requests): %s", run_info["seconds"],
             ", ".join(f"{v} {k}" for k, v in scan.counts.items()), scan.google.requests, shown)
    for problem in run_info["problems"]:
        log.warning("problem: %s", problem)
    return 0


def _load_config():
    config = json.loads((ROOT / "flights.json").read_text(encoding="utf-8"))
    local = ROOT / "flights.local.json"
    if local.exists():
        config.update(json.loads(local.read_text(encoding="utf-8")))
    route = os.environ.get("FLIGHT_ROUTE", "").strip()
    if route:  # "YUL Montreal, LHR London"
        ends = []
        for part in route.split(",")[:2]:
            code, _, city = part.strip().partition(" ")
            ends.append({"code": code.upper(), "city": city.strip() or code.upper()})
        if len(ends) == 2 and all(len(e["code"]) == 3 and e["code"].isalpha() for e in ends):
            config["from"], config["to"] = ends
        else:
            log.error("FLIGHT_ROUTE should look like \"YUL Montreal, LHR London\"; ignoring it")
    return config


def _setup_logging():
    """Everything goes to logs/flights.log; the console (the public GitHub log) skips the detail lines, which name
    flight numbers."""
    handlers = [logging.handlers.RotatingFileHandler(ROOT / "logs" / "flights.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")]
    if sys.stderr:
        console = logging.StreamHandler()
        console.setLevel(logging.INFO)
        handlers.append(console)
    logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)


@contextlib.contextmanager
def _single_instance(path, stale_after=3600):
    with contextlib.suppress(OSError):
        if time.time() - path.stat().st_mtime > stale_after:
            path.unlink()
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        yield False
        return
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield True
    finally:
        with contextlib.suppress(OSError):
            path.unlink()


if __name__ == "__main__":
    sys.exit(main())
