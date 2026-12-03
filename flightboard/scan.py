"""The month-by-month search behind the flight board. flights.py runs it once an hour.

The board lists round trips: leave in a given month and fly back 8 to 10 days later (flights.json "stay_days").

How one run works:
1. Google's fare calendar gives the lowest round-trip fare for every pair of dates in the next 12 months: each
   departure day with each return 8 to 10 days later (6 requests).
2. Month by month, the cheapest date pairs are opened: first the outbound flights, each with the cheapest round
   trip it's part of; then, for the cheapest of those, the return flights that go with it, each with that round
   trip's price. The cheapest round trips then get a booking check: who sells that exact pair of flights and for how
   much. Only the airline itself or a trusted travel site counts, selling the whole round trip as one ticket or as
   one ticket each way (see sellers.py).
3. A month is done once its 10 cheapest checked round trips can't be beaten by anything not looked at yet: every
   date pair, outbound flight and round trip left is already dearer than the 10th.

Results are kept between runs (data/flights_state.json), so a run only re-opens what is out of date: each month's
two cheapest date pairs every hour, other pairs every few hours, and any pair whose calendar fare has dropped.
"""
import calendar
import datetime
import logging
import time

from carboard.http import FetchError, Fetcher

from . import google, sellers

log = logging.getLogger("flightboard")
OUT_SLOTS = 20  # cheapest outbound flights kept per date pair
BACK_SLOTS = 10  # cheapest return flights kept per outbound flight
VERSION = 2  # saved results from an older version of the search (one way) are started over


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


def parse(stamp):
    return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def flight_key(f):
    """One exact flight or connection by its flight numbers, as Google's booking check needs them."""
    return "|".join(f"{s['airline']}{s['number']}@{s['dep']}" for s in f["segments"])


def trip_key(f):
    """The same flights whatever the codeshare numbers: airports and local departure times."""
    return "|".join(f"{s['from']}-{s['to']}@{s['dep']}" for s in f["segments"])


def round_key(out, back, key=trip_key):
    return key(out) + "||" + key(back)


def pair_days(pair):
    """'2027-01-20/2027-01-29' -> ('2027-01-20', '2027-01-29')"""
    out, back = pair.split("/")
    return out, back


def stay_of(pair):
    out, back = pair_days(pair)
    return (datetime.date.fromisoformat(back) - datetime.date.fromisoformat(out)).days


def local_today(now, zone):
    """Today where the trip starts (flights.json "time_zone")."""
    try:
        from zoneinfo import ZoneInfo
        return now.astimezone(ZoneInfo(zone)).date()
    except Exception:  # no time zone database (Windows without tzdata): close enough for picking dates
        return (now - datetime.timedelta(hours=5)).date()


def months_from(first, count):
    months = []
    for i in range(count):
        year, month = divmod(first.month - 1 + i, 12)
        months.append(f"{first.year + year:04d}-{month + 1:02d}")
    return months


class Scan:
    def __init__(self, config, state, now=None, deadline=None, limits=None):
        self.config = config
        self.state = state
        self.now = now or utc_now()
        self.deadline = deadline
        self.origin, self.dest = config["from"]["code"], config["to"]["code"]
        self.stay = tuple(config["stay_days"])
        pace = config["pacing"]
        self.google = Fetcher(min_gap=pace["google_seconds"], jitter=pace["jitter_seconds"], retries=1)
        self.limits = {**config["limits"], **(limits or {})}
        self.counts = {"calendar": 0, "outbound": 0, "return": 0, "checks": 0, "retries": 0}
        self.problems = []
        self.google_stopped = None
        self._failed = set()  # date pairs and outbound flights whose request failed in this run
        self._calendar_ok = set()  # months the fare calendar answered for in this run
        today = local_today(self.now, config.get("time_zone", "America/Toronto"))
        self.first_day = (today + datetime.timedelta(days=1)).isoformat()
        # Airlines sell about 11 months ahead; Google refuses calendar requests that reach further.
        self.last_day = (today + datetime.timedelta(days=config.get("days_ahead", 330))).isoformat()
        self.months = months_from(today, config["months"])
        for name in ("calendar", "pairs", "returns", "offers", "places", "airlines", "history"):
            state.setdefault(name, {})

    # ---- one run ----

    def run(self):
        self._prune()
        missing = self._calendar()
        self._search()
        # Google's empty answers come in bursts, so a calendar request that failed may well work minutes later.
        if missing and self._time_left() and not self.google_stopped and len(self._calendar(missing, rounds=1)) < len(missing):
            self._search()
        return self.remember(self.board())

    def _time_left(self):
        return self.deadline is None or time.monotonic() < self.deadline

    def _google(self, what, call):
        """Every Google request goes through here. Google often answers a request without results: now and then
        from most places, about half the time (in bursts) from GitHub's servers. Slowing down doesn't change that,
        but asking again does, so each request gets a few tries, a few seconds apart. Being told to slow down
        outright (HTTP 429/403) stops Google for the rest of the run, keeping what earlier runs found."""
        attempts = self.config["pacing"].get("google_attempts", 4)
        for attempt in range(1, attempts + 1):
            if self.google_stopped or (attempt > 1 and not self._time_left()):
                return None
            try:
                return call()
            except FetchError as e:
                message = str(e).split(" for http")[0]  # the URL spells out the route; the logs are public
                if "HTTP 429" in message or "HTTP 403" in message:
                    log.warning("%s: %s", what, message)
                    self.google_stopped = f"Google asked us to slow down ({message})"
                    self.problems.append(self.google_stopped)
                    return None
                if attempt == attempts:
                    log.warning("%s: %s (%d tries)", what, message, attempts)
                else:
                    log.debug("%s: %s (trying again)", what, message)
                    self.counts["retries"] += 1
                    time.sleep(3)
            except (ValueError, KeyError, TypeError, IndexError) as e:  # a page that changed shape
                log.exception("%s: couldn't read the answer", what)
                self.problems.append(f"{what}: {type(e).__name__}")
                return None
        return None

    def _calendar(self, chunks=None, rounds=2):
        """The lowest round-trip fare for every date pair, two months of departures per request. Without it a month
        can't be searched at all, so a request that fails all its tries gets a second round after the others.
        Returns the requests that still failed."""
        if chunks is None:
            chunks = []
            for i in range(0, len(self.months), 2):
                chunk = self.months[i:i + 2]
                start = max(f"{chunk[0]}-01", self.first_day)
                year, month = map(int, chunk[-1].split("-"))
                end = min(f"{chunk[-1]}-{calendar.monthrange(year, month)[1]:02d}", self.last_day)
                if start <= end:
                    chunks.append((chunk, start, end))
        for _ in range(rounds):
            failed = []
            for chunk, start, end in chunks:
                prices = self._google(f"calendar {start}..{end}",
                                      lambda: google.calendar(self.google, self.origin, self.dest, start, end, self.stay))
                if prices is None:
                    failed.append((chunk, start, end))
                    continue
                self.counts["calendar"] += 1
                self._calendar_ok.update(chunk)
                for (out, back), price in prices.items():
                    pair = f"{out}/{back}"
                    if start <= out <= end and self.stay[0] <= stay_of(pair) <= self.stay[1]:
                        self.state["calendar"][pair] = {"price": price, "checked": iso(self.now)}
            chunks = failed
            if not chunks or self.google_stopped or not self._time_left():
                break
        return chunks

    # ---- the per-month search ----

    def _search(self):
        """Best first: each round gives every unfinished month one step, so a short run still covers them all."""
        done = set()
        steps = {"pair": self._open_pair, "outbound": self._open_outbound, "check": self._check}
        while len(done) < len(self.months) and self._time_left() and not self.google_stopped:
            progressed = False
            for month in self.months:
                if month in done:
                    continue
                if not self._time_left() or self.google_stopped:
                    break
                step = self._next_step(month, pairs=self.counts["outbound"] < self.limits["outbound_pages"],
                                       outbounds=self.counts["return"] < self.limits["return_pages"],
                                       checks=self.counts["checks"] < self.limits["booking_checks"])
                if step is None:
                    done.add(month)
                    continue
                kind, target = step
                steps[kind](target)
                progressed = True
            if not progressed:
                break

    def _next_step(self, month, pairs=True, outbounds=True, checks=True, retry_failed=False):
        """The cheapest thing left that could still make this month's top 10, or None when the month is settled.
        What failed in this run is left out unless retry_failed (it's tried again next run)."""
        trips = self.trips(month)
        top = self._top(trips)
        cutoff = top[-1]["price"] if len(top) >= self.config["per_month"] else float("inf")
        # What's on the board is kept current even when nothing cheaper could replace it.
        shown = {id(t) for t in top}
        shown_pairs = {t["pair"] for t in top}
        shown_outs = {(t["pair"], flight_key(t["out"])) for t in top}
        best = None

        def consider(price, rank, kind, target):
            nonlocal best
            if best is None or (price, rank) < (best[0], best[1]):
                best = (price, rank, kind, target)

        for t in trips.values() if checks else ():
            if t["needs_check"] and (retry_failed or not t["check_failed"]) and (t["google_price"] < cutoff or id(t) in shown):
                consider(t["google_price"], 0, "check", t)
        for pair, out in self._stale_outbounds(month, retry_failed) if outbounds else ():
            if out["price"] < cutoff or (pair, flight_key(out)) in shown_outs:
                consider(out["price"], 1, "outbound", (pair, out))
        for pair in self._stale_pairs(month, retry_failed) if pairs else ():
            price = self.state["calendar"][pair]["price"]
            if price < cutoff or pair in shown_pairs:
                consider(price, 2, "pair", pair)
        return None if best is None else (best[2], best[3])

    def _top(self, trips):
        def order(t):
            return t["price"], (t["out"]["minutes"] or 0) + (t["back"]["minutes"] or 0), t["out"]["segments"][0]["dep"]
        return sorted((t for t in trips.values() if t["price"] is not None), key=order)[:self.config["per_month"]]

    def _month_pairs(self, month):
        """The month's date pairs that have a calendar fare, cheapest first."""
        cal = self.state["calendar"]
        return sorted((p for p in cal if p[:7] == month and p[:10] >= self.first_day), key=lambda p: (cal[p]["price"], p))

    def _stale_pairs(self, month, retry_failed=False):
        """Date pairs worth (re)opening, cheapest calendar fare first."""
        cal = self.state["calendar"]
        pairs = self._month_pairs(month)
        hot = set(pairs[:self.config["refresh"]["hourly_pairs_per_month"]])
        other = datetime.timedelta(hours=self.config["refresh"]["other_pairs_hours"])
        stale = []
        for p in pairs:
            if p in self._failed and not retry_failed:
                continue
            seen = self.state["pairs"].get(p)
            if not seen:
                stale.append(p)
                continue
            age = self.now - parse(seen["checked"])
            dropped = cal[p]["price"] < seen.get("calendar_price", float("inf"))
            if (age >= (datetime.timedelta(minutes=50) if p in hot else other) or dropped) and seen["checked"] < iso(self.now):
                stale.append(p)
        return stale

    def _stale_outbounds(self, month, retry_failed=False):
        """Outbound flights of opened date pairs whose return flights are missing or out of date: never fetched,
        the outbound's round-trip fare changed since, or older than the refresh interval."""
        limit = datetime.timedelta(hours=self.config["refresh"]["other_pairs_hours"])
        stale = []
        for pair, seen in self.state["pairs"].items():
            if pair[:7] != month or pair[:10] < self.first_day:
                continue
            for out in seen["outbounds"]:
                key = f"{pair}|{flight_key(out)}"
                if key in self._failed and not retry_failed:
                    continue
                got = self.state["returns"].get(key)
                if got and (got["checked"] >= iso(self.now)
                            or (got["out_price"] == out["price"] and self.now - parse(got["checked"]) < limit)):
                    continue
                stale.append((pair, out))
        return stale

    def _left_out(self, flight, back):
        start, end = (self.dest, self.origin) if back else (self.origin, self.dest)
        return flight.get("self_transfer") or sellers.left_out(flight, start, end)

    def _keep(self, flights, day, slots, back):
        kept = []
        for f in sorted(flights, key=lambda f: (f["price"], f["minutes"] or 0)):
            self._learn_names(f)
            if f["segments"][0]["dep"][:10] != day or self._left_out(f, back):
                continue
            kept.append(_compact(f))
            if len(kept) >= slots:
                break
        return kept

    def _open_pair(self, pair):
        out_day, back_day = pair_days(pair)
        flights = self._google(f"outbound flights {pair}",
                               lambda: google.day(self.google, self.origin, self.dest, out_day, back_date=back_day))
        if flights is None:
            self._failed.add(pair)
            return
        self.counts["outbound"] += 1
        kept = self._keep(flights, out_day, OUT_SLOTS, back=False)
        self.state["pairs"][pair] = {"checked": iso(self.now), "calendar_price": self.state["calendar"][pair]["price"],
                                     "outbounds": kept}
        log.info("outbound flights %s: %d, %d kept (cheapest round trip %s)", pair, len(flights), len(kept),
                 kept[0]["price"] if kept else "-")

    def _open_outbound(self, target):
        pair, out = target
        out_day, back_day = pair_days(pair)
        key = f"{pair}|{flight_key(out)}"
        flights = self._google(f"return flights {pair}",
                               lambda: google.day(self.google, self.origin, self.dest, out_day, back_date=back_day,
                                                  outbound=out["segments"]))
        if flights is None:
            self._failed.add(key)
            return
        self.counts["return"] += 1
        kept = self._keep(flights, back_day, BACK_SLOTS, back=True)
        self.state["returns"][key] = {"checked": iso(self.now), "out_price": out["price"], "returns": kept}
        log.info("return flights %s: %d, %d kept (cheapest round trip %s)", pair, len(flights), len(kept),
                 kept[0]["price"] if kept else "-")

    def _check(self, t):
        out, back = t["out"], t["back"]
        out_day, back_day = pair_days(t["pair"])
        key = round_key(out, back, flight_key)
        options = self._google(f"booking check {t['pair']}",
                               lambda: google.sellers(self.google, self.origin, self.dest, out_day, out["segments"],
                                                      back_day, back["segments"]))
        if options is None:
            self.state["offers"].setdefault(key, {})["failed"] = iso(self.now)
            return
        self.counts["checks"] += 1
        usable = sellers.usable_offers(options, out["segments"], back["segments"])
        self.state["offers"][key] = {"checked": iso(self.now), "google_price": t["google_price"], "sellers": usable,
                                     "others": sellers.other_offers(options)}
        found = ", ".join(f"{s['name']} {s['price']}" for s in usable) or "no seller we trust"
        # Flight numbers only go to the log file: the GitHub logs are public, and they would give the route away.
        log.debug("check %s (Google %s): %s", key, t["google_price"], found)
        log.info("check %s (Google %s): %s", t["pair"], t["google_price"], found)

    # ---- ranking ----

    def trips(self, month):
        """Every known round trip leaving in the month:
        {key: {pair, out, back, google_price, needs_check, check_failed, sellers, others, checked, price}}."""
        trips = {}
        for pair, seen in self.state["pairs"].items():
            if pair[:7] != month or pair[:10] < self.first_day:
                continue
            for out in seen["outbounds"]:
                if self._left_out(out, False):
                    continue
                got = self.state["returns"].get(f"{pair}|{flight_key(out)}") or {}
                for back in got.get("returns", []):
                    if not self._left_out(back, True):
                        trips.setdefault(round_key(out, back), {"pair": pair, "out": out, "back": back})
        offer_age = datetime.timedelta(hours=self.config["refresh"]["booking_check_hours"])
        recent = iso(self.now - datetime.timedelta(minutes=30))
        for t in trips.values():
            t["google_price"] = t["back"]["price"]  # the price of this exact round trip on the return-flights page
            offers = self.state["offers"].get(round_key(t["out"], t["back"], flight_key)) or {}
            current = bool(offers.get("checked")) and offers.get("google_price") == t["google_price"]
            t["needs_check"] = not (current and self.now - parse(offers["checked"]) < offer_age)
            t["check_failed"] = bool(offers.get("failed")) and offers["failed"] >= recent
            t["checked"] = offers["checked"] if current else None
            t["others"] = offers.get("others", []) if current else []
            t["sellers"] = sorted(offers["sellers"] if current else [], key=lambda s: (s["price"], not s["airline"], s["name"]))
            t["price"] = t["sellers"][0]["price"] if t["sellers"] else None
        return trips

    def board(self):
        """The finished board: every month's 10 cheapest round trips, ready for render.py."""
        months = []
        cal = self.state["calendar"]
        for month in self.months:
            top = self._top(self.trips(month))
            # Not settled while its fare calendar hasn't answered yet, or something it needs failed this run.
            settled = not self._calendar_missing(month) and self._next_step(month, retry_failed=True) is None
            pairs = self._month_pairs(month)
            # Other date pairs whose calendar fare is as low as the tenth trip (ties are common): worth a look too.
            limit = top[-1]["price"] if len(top) >= self.config["per_month"] else None
            used = {t["pair"] for t in top}
            also = [{"out": p[:10], "back": p[11:], "price": cal[p]["price"],
                     "url": google.search_url(self.origin, self.dest, p[:10], back_date=p[11:])}
                    for p in pairs if limit is not None and p not in used and cal[p]["price"] <= limit][:12]
            months.append({
                "month": month,
                "flights": [self._card(t) for t in top],
                "also": also,
                "settled": settled,
                "pairs_open": sum(1 for p in self.state["pairs"] if p[:7] == month and p[:10] >= self.first_day),
                "pairs_priced": len(pairs),
                "calendar_low": cal[pairs[0]]["price"] if pairs else None,
            })
        return months

    def _calendar_missing(self, month):
        """True when Google's fare calendar hasn't covered this bookable month yet (its request failed)."""
        if max(f"{month}-01", self.first_day) > self.last_day:
            return False  # beyond what airlines sell yet
        return month not in self._calendar_ok and not self._month_pairs(month)

    def remember(self, months):
        """Adds what changed since earlier runs: when each trip first made the board, its previous price, and
        each month's cheapest fare a day ago."""
        history = self.state["history"]
        quiet = not history  # the very first run: nothing is "new" yet
        lows = self.state.setdefault("month_lows", {})
        for m in months:
            for card in m["flights"]:
                seen = history.get(card["key"])
                if seen is None:
                    seen = history[card["key"]] = {"first": iso(self.now), "price": card["price"], "quiet": quiet}
                elif seen["price"] != card["price"]:
                    seen.update(was=seen["price"], price=card["price"], changed=iso(self.now))
                seen["seen"] = iso(self.now)
                card["first"] = None if seen.get("quiet") else seen["first"]
                if seen.get("was") and self.now - parse(seen["changed"]) < datetime.timedelta(days=7):
                    card["was"], card["changed"] = seen["was"], seen["changed"]
            low = m["flights"][0]["price"] if m["flights"] else None
            points = lows.get(m["month"], [])
            recent = [p for p in points if self.now - parse(p[0]) <= datetime.timedelta(hours=49)]
            points = [p for p in points if p not in recent][-1:] + recent  # plus the value that was current before
            if low is not None and (not points or points[-1][1] != low):
                points.append([iso(self.now), low])
            lows[m["month"]] = points
            day_ago = [p for p in points if self.now - parse(p[0]) >= datetime.timedelta(hours=23)]
            m["low_day_ago"] = day_ago[-1][1] if day_ago else None
        cutoff = iso(self.now - datetime.timedelta(days=14))
        for key in [k for k, v in history.items() if v["seen"] < cutoff or k.split("@", 1)[1][:10] < self.first_day]:
            del history[key]
        for month in [m for m in lows if m not in self.months]:
            del lows[month]
        return months

    def _card(self, t):
        out, back = t["out"], t["back"]
        out_day, back_day = pair_days(t["pair"])
        url = google.booking_url(self.origin, self.dest, out_day, out["segments"], back_day, back["segments"])
        return {
            "key": round_key(out, back),
            "price": t["price"],
            "url": url,  # every seller's price opens this page, which has a button for each of them
            "offers": t["sellers"],
            "others": t["others"],
            "out": {"segments": out["segments"], "minutes": out["minutes"]},
            "back": {"segments": back["segments"], "minutes": back["minutes"]},
            "checked": t["checked"],
        }

    # ---- housekeeping ----

    def _learn_names(self, f):
        for s in f["segments"]:
            for code, name in ((s["from"], s.get("from_name")), (s["to"], s.get("to_name"))):
                if name:
                    self.state["places"].setdefault(code, {})["airport"] = name
            if s.get("airline_name"):
                self.state["airlines"][s["airline"]] = s["airline_name"]
        for stop in f.get("layovers") or []:
            if stop.get("city") and stop.get("at"):
                self.state["places"].setdefault(stop["at"], {})["city"] = stop["city"]

    def _prune(self):
        """Drop dates that have passed, calendar fares Google hasn't confirmed for a day, date pairs nobody has
        needed for two days (every pair that matters is re-opened at least every few hours), and return flights and
        checks nothing refers to any more."""
        cal = self.state["calendar"]
        day_old = iso(self.now - datetime.timedelta(days=1))
        for p in [p for p, v in cal.items() if p[:10] < self.first_day or v["checked"] < day_old]:
            del cal[p]
        unused = iso(self.now - datetime.timedelta(days=2))
        pairs = self.state["pairs"]
        for p in [p for p, v in pairs.items() if p[:10] < self.first_day or v["checked"] < unused]:
            del pairs[p]
        wanted = {f"{p}|{flight_key(f)}" for p, v in pairs.items() for f in v["outbounds"]}
        returns = self.state["returns"]
        for key in [k for k, v in returns.items() if k not in wanted or v["checked"] < unused]:
            del returns[key]
        wanted = {k.split("|", 1)[1] + "||" + flight_key(b) for k, v in returns.items() for b in v["returns"]}
        for key in [k for k in self.state["offers"] if k not in wanted]:
            del self.state["offers"][key]


def _compact(f):
    """What's kept of a flight between runs (airport and airline names live in their own tables)."""
    return {"price": f["price"], "minutes": f["minutes"],
            "segments": [{k: s[k] for k in ("from", "to", "dep", "arr", "minutes", "airline", "number", "operator", "aircraft")}
                         for s in f["segments"]]}
