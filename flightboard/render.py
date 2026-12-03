"""Turns the day-by-day results into flights.html: one page; the month and day pickers work without reloading.

The page carries every day's round trips, so they're packed tightly: each flight segment is a short list instead of
named fields, and the flights of one way that several of a day's round trips share are listed once (board_template.html
unpacks them)."""
import json
from pathlib import Path

TEMPLATE = Path(__file__).with_name("board_template.html")
SEGMENT = ("from", "to", "dep", "arr", "minutes", "airline", "number", "operator", "aircraft")


def write(path, months, state, config, run_info):
    places, airlines = set(), set()
    for month in months:
        for day in month.get("days", []):
            for card in day["flights"]:
                for s in card["out"]["segments"] + card["back"]["segments"]:
                    places.update((s["from"], s["to"]))
                    airlines.update(code for code in (s["airline"], s.get("operator")) if code)
    data = {
        "route": {"from": config["from"], "to": config["to"]},
        "per": config["per_day"],
        "stay": config["stay_days"],
        "days": run_info.get("days"),
        "generated": run_info.get("finished") or run_info.get("started"),
        "next": run_info.get("next"),
        "problems": run_info.get("problems", []),
        "places": {code: state.get("places", {}).get(code, {}) for code in sorted(places)},
        "airlines": {code: state["airlines"][code] for code in sorted(airlines) if code in state.get("airlines", {})},
        "months": [_pack_month(m) for m in months],
    }
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__FLIGHT_DATA__*/null", payload)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(html, encoding="utf-8")
    tmp.replace(path)


def _pack_month(month):
    days = []
    for day in month.get("days", []):  # a board saved by an older version has none; the next search makes them
        legs, index = [], {}

        def leg(half):
            segments = [[s.get(k) for k in SEGMENT] for s in half["segments"]]
            key = json.dumps(segments)
            if key not in index:
                index[key] = len(legs)
                legs.append([half["minutes"], segments])
            return index[key]

        trips = []
        for card in day["flights"]:
            trip = {k: v for k, v in card.items() if k not in ("key", "out", "back") and v not in (None, [], "")}
            trip["offers"] = [{k: v for k, v in o.items() if v not in (None, [], "")} for o in card["offers"]]
            trip.update(out=leg(card["out"]), back=leg(card["back"]))
            trips.append(trip)
        days.append({"day": day["day"], "fares": day["fares"], "settled": day["settled"], "legs": legs, "trips": trips})
    return {"month": month["month"], "settled": month.get("settled"), "low_day_ago": month.get("low_day_ago"), "days": days}
