"""Turns the month-by-month results into flights.html: one page, and the month switcher works without reloading."""
import json
from pathlib import Path

TEMPLATE = Path(__file__).with_name("board_template.html")


def write(path, months, state, config, run_info):
    places, airlines = set(), set()
    for month in months:
        for card in month["flights"]:
            for s in card["out"]["segments"] + card["back"]["segments"]:
                places.update((s["from"], s["to"]))
                airlines.update(code for code in (s["airline"], s.get("operator")) if code)
    data = {
        "route": {"from": config["from"], "to": config["to"]},
        "per": config["per_month"],
        "stay": config["stay_days"],
        "generated": run_info.get("finished") or run_info.get("started"),
        "next": run_info.get("next"),
        "problems": run_info.get("problems", []),
        "places": {code: state.get("places", {}).get(code, {}) for code in sorted(places)},
        "airlines": {code: state["airlines"][code] for code in sorted(airlines) if code in state.get("airlines", {})},
        "months": months,
    }
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__FLIGHT_DATA__*/null", payload)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(html, encoding="utf-8")
    tmp.replace(path)
