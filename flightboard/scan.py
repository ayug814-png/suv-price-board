"""The month-by-month search behind the flight board. flights.py runs it once an hour.

How one run works:
1. Google's fare calendar gives the lowest fare on every day of the next 12 months (6 requests).
2. Month by month, the cheapest days are opened (every flight that day, with its layovers and Google's lowest
   price), and the cheapest flights get a booking check: who sells that exact trip and for how much. Only the
   airline itself or a trusted travel site selling the whole trip as one ticket counts (see sellers.py).
3. It stops for a month once its 10 cheapest checked flights can't be beaten by anything unchecked: every day
   not opened yet, and every flight not checked yet, is already dearer than the 10th.
4. Priceline is read for each month's two cheapest days and joins in as one more seller.

Results are kept between runs (data/flights_state.json), so a run only re-opens what is out of date: the cheapest
two days of each month every hour, other days every few hours, and any day whose calendar fare has dropped.
"""
import calendar
import datetime
import logging
import threading
import time

from carboard.http import FetchError, Fetcher

from . import fx, google, priceline, sellers

log = logging.getLogger("flightboard")
DAY_SLOTS = 30  # cheapest flights kept per day; the 10 per month never reach further down than this


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


def parse(stamp):
    return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def flight_key(f):
    """One exact itinerary by its flight numbers, as Google's booking check needs them."""
    return "|".join(f"{s['airline']}{s['number']}@{s['dep']}" for s in f["segments"])


def trip_key(f):
    """The same trip on any site: airports and local departure times (codeshares carry other flight numbers)."""
    return "|".join(f"{s['from']}-{s['to']}@{s['dep']}" for s in f["segments"])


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


def days_of(month, first_day):
    year, number = map(int, month.split("-"))
    days = (f"{month}-{d:02d}" for d in range(1, calendar.monthrange(year, number)[1] + 1))
    return [d for d in days if d >= first_day]


class Scan:
    def __init__(self, config, state, now=None, deadline=None, limits=None):
        self.config = config
        self.state = state
        self.now = now or utc_now()
        self.deadline = deadline
        self.origin, self.dest = config["from"]["code"], config["to"]["code"]
        pace = config["pacing"]
        self.google = Fetcher(min_gap=pace["google_seconds"], jitter=pace["jitter_seconds"], retries=1)
        self.pcln = Fetcher(min_gap=pace["priceline_seconds"], jitter=pace["jitter_seconds"], retries=1)
        self.limits = {**config["limits"], **(limits or {})}
        self.counts = {"calendar": 0, "days": 0, "checks": 0, "priceline": 0}
        self.problems = []
        self.google_stopped = None
        self._misses = 0  # requests in a row that came back empty
        self._failed_days = set()
        self._pcln_results = {}
        today = local_today(self.now, config.get("time_zone", "America/Toronto"))
        self.first_day = (today + datetime.timedelta(days=1)).isoformat()
        # Airlines sell about 11 months ahead; Google refuses calendar requests that reach further.
        self.last_day = (today + datetime.timedelta(days=config.get("days_ahead", 330))).isoformat()
        self.months = months_from(today, config["months"])
        for name in ("calendar", "days", "offers", "priceline", "places", "airlines", "history"):
            state.setdefault(name, {})

    # ---- one run ----

    def run(self):
        self._prune()
        self._rate()
        self._calendar()
        pcln = self._start_priceline()
        self._search()
        if pcln:
            pcln.join()
            self._merge_priceline()
        return self.remember(self.board())

    def _time_left(self):
        return self.deadline is None or time.monotonic() < self.deadline

    def _google(self, what, call):
        """Every Google request goes through here. Google now and then answers a request without results, more
        often in bursts; that one is tried again after a pause, and if it keeps happening the search slows down.
        Being told to slow down outright (HTTP 429/403) stops Google for the rest of the run, keeping what earlier
        runs found, instead of hammering on."""
        for attempt in (1, 2):
            if self.google_stopped:
                return None
            try:
                answer = call()
                self._misses = 0
                return answer
            except FetchError as e:
                message = str(e).split(" for http")[0]  # the URL spells out the route; the logs are public
                log.warning("%s: %s%s", what, message, "" if attempt == 2 else " (trying once more)")
                if "HTTP 429" in message or "HTTP 403" in message:
                    self.google_stopped = f"Google asked us to slow down ({message})"
                    self.problems.append(self.google_stopped)
                    return None
                self._misses += 1
                if self._misses >= 3 and self.google.min_gap < 15:
                    self.google.min_gap = min(15, self.google.min_gap * 1.5)
                    log.info("Google keeps answering empty; slowing to one request every %.0f s or so", self.google.min_gap)
                    self._misses = 0
                if attempt == 1:
                    time.sleep(10)
            except (ValueError, KeyError, TypeError, IndexError) as e:  # a page that changed shape
                log.exception("%s: couldn't read the answer", what)
                self.problems.append(f"{what}: {type(e).__name__}")
                return None
        return None

    def _rate(self):
        saved = self.state.get("fx")
        if saved and self.now - parse(saved["checked"]) < datetime.timedelta(hours=12):
            return
        try:
            rate, day = fx.usd_cad(Fetcher(min_gap=0, jitter=0, retries=1))
            self.state["fx"] = {"rate": rate, "date": day, "checked": iso(self.now)}
        except (FetchError, ValueError, KeyError, IndexError) as e:
            log.warning("exchange rate: %s (keeping the last one)", e)

    def _calendar(self):
        """The lowest fare on each day, two months per request."""
        for i in range(0, len(self.months), 2):
            chunk = self.months[i:i + 2]
            start = max(f"{chunk[0]}-01", self.first_day)
            year, month = map(int, chunk[-1].split("-"))
            end = min(f"{chunk[-1]}-{calendar.monthrange(year, month)[1]:02d}", self.last_day)
            if start > end:
                continue
            prices = self._google(f"calendar {start}..{end}",
                                  lambda: google.calendar(self.google, self.origin, self.dest, start, end))
            if prices is None:
                continue
            self.counts["calendar"] += 1
            for day, price in prices.items():
                if self.first_day <= day <= end:
                    self.state["calendar"][day] = {"price": price, "checked": iso(self.now)}

    # ---- the per-month search ----

    def _search(self):
        """Best first: each round gives every unfinished month one step, so a short run still covers them all."""
        done = set()
        while len(done) < len(self.months) and self._time_left() and not self.google_stopped:
            progressed = False
            for month in self.months:
                if month in done:
                    continue
                if not self._time_left() or self.google_stopped:
                    break
                step = self._next_step(month, days=self.counts["days"] < self.limits["day_pages"],
                                       checks=self.counts["checks"] < self.limits["booking_checks"])
                if step is None:
                    done.add(month)
                    continue
                kind, target = step
                if kind == "day":
                    self._open_day(target)
                else:
                    self._check(target)
                progressed = True
            if not progressed:
                break

    def _next_step(self, month, days=True, checks=True):
        """The cheapest thing left that could still make this month's top 10, or None when the month is settled."""
        trips = self.trips(month)
        top = self._top(trips)
        cutoff = top[-1]["price"] if len(top) >= self.config["per_month"] else float("inf")
        # What's on the board is kept current even when nothing cheaper could replace it.
        shown, shown_days = {id(t) for t in top}, {t["day"] for t in top}
        best = None
        for t in trips.values() if checks else ():
            if t["needs_check"] and not t.get("check_failed") and (t["google_price"] < cutoff or id(t) in shown):
                if best is None or t["google_price"] < best[0]:
                    best = (t["google_price"], 0, "check", t["google"])
        for day in self._stale_days(month) if days else ():
            price = self.state["calendar"][day]["price"]
            if (price < cutoff or day in shown_days) and (best is None or (price, 1) < best[:2]):
                best = (price, 1, "day", day)
        return None if best is None else (best[2], best[3])

    def _top(self, trips):
        def order(t):
            f = t.get("google") or t["priceline"]
            return t["price"], f["minutes"] or 0, f["segments"][0]["dep"]
        return sorted((t for t in trips.values() if t["price"] is not None), key=order)[:self.config["per_month"]]

    def _stale_days(self, month):
        """Days of the month worth (re)opening, cheapest calendar fare first."""
        days = [d for d in days_of(month, self.first_day) if d in self.state["calendar"]]
        days.sort(key=lambda d: self.state["calendar"][d]["price"])
        hot = set(days[:self.config["refresh"]["hourly_days_per_month"]])
        stale = []
        for d in days:
            if d in self._failed_days:
                continue
            seen = self.state["days"].get(d)
            if not seen:
                stale.append(d)
                continue
            age = self.now - parse(seen["checked"])
            limit = datetime.timedelta(minutes=50) if d in hot else datetime.timedelta(hours=self.config["refresh"]["other_days_hours"])
            dropped = self.state["calendar"][d]["price"] < seen.get("calendar_price", float("inf"))
            if (age >= limit or dropped) and seen["checked"] < iso(self.now):
                stale.append(d)
        return stale

    def _open_day(self, day):
        flights = self._google(f"day {day}", lambda: google.day(self.google, self.origin, self.dest, day))
        if flights is None:
            self._failed_days.add(day)
            return
        self.counts["days"] += 1
        kept = []
        for f in sorted(flights, key=lambda f: (f["price"], f["minutes"] or 0)):
            self._learn_names(f)
            if f["self_transfer"] or sellers.left_out(f, self.origin, self.dest):
                continue
            kept.append(_compact(f))
            if len(kept) >= DAY_SLOTS:
                break
        self.state["days"][day] = {"checked": iso(self.now), "calendar_price": self.state["calendar"][day]["price"],
                                   "lowest": min((f["price"] for f in flights), default=None), "flights": kept}
        log.info("day %s: %d flights, %d kept (cheapest kept %s)", day, len(flights), len(kept),
                 kept[0]["price"] if kept else "-")

    def _check(self, flight):
        key = flight_key(flight)
        options = self._google(f"booking check ({flight['segments'][0]['dep'][:10]})",
                               lambda: google.sellers(self.google, self.origin, self.dest, flight["segments"][0]["dep"][:10], flight["segments"]))
        if options is None:
            self.state["offers"].setdefault(key, {})["failed"] = iso(self.now)
            return
        self.counts["checks"] += 1
        usable = sellers.usable_offers(options, len(flight["segments"]))
        self.state["offers"][key] = {"checked": iso(self.now), "google_price": flight["price"], "sellers": usable,
                                     "others": sellers.other_offers(options)}
        found = ", ".join(f"{s['name']} {s['price']}" for s in usable) or "no single-ticket seller we trust"
        # Flight numbers only go to the log file: the GitHub logs are public, and they would give the route away.
        log.debug("check %s (Google %s): %s", key, flight["price"], found)
        log.info("check %s (Google %s): %s", flight["segments"][0]["dep"][:10], flight["price"], found)

    # ---- Priceline, alongside Google ----

    def _start_priceline(self):
        if not self.config["priceline"]["enabled"] or not self.state.get("fx"):
            return None
        days = []
        for month in self.months:
            ranked = sorted((d for d in days_of(month, self.first_day) if d in self.state["calendar"]),
                            key=lambda d: self.state["calendar"][d]["price"])
            for d in ranked[:self.config["priceline"]["days_per_month"]]:
                seen = self.state["priceline"].get(d)
                if not seen or self.now - parse(seen["checked"]) >= datetime.timedelta(minutes=50):
                    days.append(d)
        days = days[:self.limits["priceline_pages"]]
        if not days:
            return None
        thread = threading.Thread(target=self._priceline_days, args=(days,), daemon=True)
        thread.start()
        return thread

    def _priceline_days(self, days):
        for day in days:
            if not self._time_left():
                break
            try:
                self._pcln_results[day] = priceline.day(self.pcln, self.origin, self.dest, day)
            except FetchError as e:
                log.warning("Priceline %s: %s", day, str(e).split(" for http")[0])
                if "HTTP 403" in str(e) or "HTTP 429" in str(e):
                    self.problems.append("Priceline asked us to slow down")
                    break
            except (ValueError, KeyError, TypeError, IndexError):
                log.exception("Priceline %s: couldn't read the page", day)

    def _merge_priceline(self):
        rate = self.state["fx"]["rate"]
        for day, flights in self._pcln_results.items():
            self.counts["priceline"] += 1
            kept = []
            for f in sorted(flights, key=lambda f: f["usd"]):
                if f["self_transfer"] or sellers.left_out(f, self.origin, self.dest) or not f["segments"][0]["dep"].startswith(day):
                    continue
                f["price"] = round(f["usd"] * rate)
                kept.append(_compact(f))
            self.state["priceline"][day] = {"checked": iso(self.now), "rate": rate, "flights": kept}
            log.info("Priceline %s: %d flights, %d kept", day, len(flights), len(kept))

    # ---- ranking ----

    def trips(self, month):
        """Every known trip in the month, merged across sites by its flights:
        {trip_key: {google, priceline, google_price, needs_check, sellers, price}}."""
        trips = {}
        offer_age = datetime.timedelta(hours=self.config["refresh"]["booking_check_hours"])
        for day in days_of(month, self.first_day):
            for f in (self.state["days"].get(day) or {}).get("flights", []):
                if not sellers.left_out(f, self.origin, self.dest):
                    trips.setdefault(trip_key(f), {"day": day}).setdefault("google", f)
            pcln = self.state["priceline"].get(day)
            if pcln and self.now - parse(pcln["checked"]) < datetime.timedelta(hours=3):
                for f in pcln["flights"]:
                    if not sellers.left_out(f, self.origin, self.dest):
                        trips.setdefault(trip_key(f), {"day": day}).setdefault("priceline", f)
        for t in trips.values():
            offers, found = None, []
            g = t.get("google")
            t["google_price"] = g["price"] if g else None
            t["needs_check"] = False
            if g:
                offers = self.state["offers"].get(flight_key(g)) or {}
                current = offers.get("checked") and offers.get("google_price") == g["price"]
                if current:
                    found += offers["sellers"]
                    t["others"] = offers.get("others", [])
                fresh = current and self.now - parse(offers["checked"]) < offer_age
                t["needs_check"] = not fresh
                t["check_failed"] = bool(offers.get("failed")) and offers["failed"] >= iso(self.now - datetime.timedelta(minutes=30))
                t["checked"] = offers.get("checked") if current else None
            if t.get("priceline"):
                p = t["priceline"]
                found.append({"name": "Priceline", "price": p["price"], "usd": p["usd"], "airline": False, "fare": None})
            found.sort(key=lambda s: (s["price"], not s["airline"], s["name"]))
            t["sellers"] = found
            t["price"] = found[0]["price"] if found else None
        return trips

    def board(self):
        """The finished board: every month's 10 cheapest, ready for render.py."""
        months = []
        for month in self.months:
            top = self._top(self.trips(month))
            settled = self._next_step(month) is None
            days = days_of(month, self.first_day)
            prices = [self.state["calendar"][d]["price"] for d in days if d in self.state["calendar"]]
            # Other days whose calendar fare is as low as the tenth flight (ties are common): worth a look too.
            limit = top[-1]["price"] if len(top) >= self.config["per_month"] else None
            used = {t["day"] for t in top}
            also = [{"day": d, "price": self.state["calendar"][d]["price"], "url": google.search_url(self.origin, self.dest, d)}
                    for d in days if limit is not None and d not in used and d in self.state["calendar"]
                    and self.state["calendar"][d]["price"] <= limit]
            months.append({
                "month": month,
                "flights": [self._card(t) for t in top],
                "also": also,
                "settled": settled,
                "days_open": sum(1 for d in days if d in self.state["days"]),
                "days_priced": len(prices),
                "calendar_low": min(prices) if prices else None,
            })
        return months

    def remember(self, months):
        """Adds what changed since earlier runs: when each flight first made the board, its previous price, and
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
        f = t.get("google") or t["priceline"]
        day = f["segments"][0]["dep"][:10]
        links = {"google": google.booking_url(self.origin, self.dest, day, f["segments"]) if t.get("google") else None,
                 "priceline": priceline.search_url(self.origin, self.dest, day) if t.get("priceline") else None}
        offers = []
        for s in t["sellers"]:
            offers.append({**s, "url": links["priceline"] if s["name"] == "Priceline" else links["google"]})
        return {
            "key": trip_key(f),
            "price": t["price"],
            "offers": offers,
            "others": t.get("others", []),
            "segments": f["segments"],
            "minutes": f["minutes"],
            "checked": t.get("checked"),
        }

    # ---- housekeeping ----

    def _learn_names(self, f):
        for s in f["segments"]:
            for code, name in ((s["from"], s.get("from_name")), (s["to"], s.get("to_name"))):
                if name:
                    self.state["places"].setdefault(code, {})["airport"] = name
            if s.get("airline_name"):
                self.state["airlines"][s["airline"]] = s["airline_name"]
        for stop in f["layovers"]:
            if stop.get("city") and stop.get("at"):
                self.state["places"].setdefault(stop["at"], {})["city"] = stop["city"]

    def _prune(self):
        """Drop days that have passed, days nobody has needed for two days (every day that matters is re-opened at
        least every few hours) and checks nothing refers to any more."""
        for name in ("calendar", "days", "priceline"):
            for day in [d for d in self.state[name] if d < self.first_day]:
                del self.state[name][day]
        unused = iso(self.now - datetime.timedelta(days=2))
        for name in ("days", "priceline"):
            for day in [d for d, seen in self.state[name].items() if seen["checked"] < unused]:
                del self.state[name][day]
        wanted = {flight_key(f) for day in self.state["days"].values() for f in day["flights"]}
        for key in [k for k in self.state["offers"] if k not in wanted]:
            del self.state["offers"][key]


def _compact(f):
    """What's kept of a flight between runs (airport and airline names live in their own tables)."""
    keep = {"price": f["price"], "minutes": f["minutes"],
            "segments": [{k: s[k] for k in ("from", "to", "dep", "arr", "minutes", "airline", "number", "operator", "aircraft")}
                         for s in f["segments"]]}
    if "usd" in f:
        keep["usd"] = f["usd"]
    return keep
