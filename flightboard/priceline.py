"""Priceline's results page for one day, read from the data the page is built from (no sign-in needed).

Priceline only quotes in US dollars; flights.py converts them at the Bank of Canada's daily rate.
"""
import datetime
import json

from carboard.http import FetchError

SEARCH = "https://www.priceline.com/m/fly/search/{origin}-{dest}-{date}/?cabin-class=ECO&num-adults=1"
MARKER = "__PRELOADED_STATE__"


def search_url(origin, dest, date):
    return SEARCH.format(origin=origin, dest=dest, date=date.replace("-", ""))


def day(fetcher, origin, dest, date):
    """The itineraries Priceline shows first for the day (its first page, about 25), in the same shape as
    google.day(), with the price in US dollars under "usd"."""
    html = fetcher.get(search_url(origin, dest, date))
    start = html.find(MARKER)
    start = html.find("{", start) if start >= 0 else -1
    if start < 0:
        raise FetchError("Priceline results page had no results data (blocked or a changed page)")
    try:
        state, _ = json.JSONDecoder().raw_decode(html, start)
    except ValueError as e:
        raise FetchError(f"Priceline results data didn't parse: {e}") from None
    listings = ((state.get("listings") or {}).get("response")) or []
    flights = []
    for listing in listings:
        flight = _itinerary(listing)
        if flight:
            flights.append(flight)
    return flights


def _itinerary(listing):
    try:
        usd = float(listing["totalPriceWithDecimal"]["price"])
        part = listing["slices"][0]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    segments = []
    for s in part.get("segments") or []:
        try:
            segments.append({
                "from": s["departInfo"]["airport"]["code"], "from_name": s["departInfo"]["airport"].get("name"),
                "to": s["arrivalInfo"]["airport"]["code"], "to_name": s["arrivalInfo"]["airport"].get("name"),
                "dep": s["departInfo"]["time"]["dateTime"][:16], "arr": s["arrivalInfo"]["time"]["dateTime"][:16],
                "minutes": _number(s.get("duration")), "airline": s["marketingAirline"], "number": str(s["flightNumber"]),
                "airline_name": None, "aircraft": s.get("equipment"),
                # Only named when another airline flies it (a codeshare), as on Google.
                "operator": s.get("operatingAirline") if s.get("operatingAirline") not in (None, s["marketingAirline"]) else None,
            })
        except (KeyError, TypeError):
            return None
    if not segments:
        return None
    names = {a.get("code"): a.get("name") for a in listing.get("airlines") or [] if isinstance(a, dict)}
    for s in segments:
        s["airline_name"] = names.get(s["airline"])
    layovers = []
    for before, after in zip(segments, segments[1:]):
        layovers.append({"minutes": _gap(before["arr"], after["dep"]), "at": before["to"], "leave_from": after["from"],
                         "name": before["to_name"], "city": None, "leave_name": after["from_name"]})
    return {
        "usd": usd,
        "airlines": [n for n in dict.fromkeys(s["airline_name"] for s in segments) if n],
        "segments": segments,
        "layovers": layovers,
        "minutes": _number(part.get("durationInMinutes")),
        "stops": len(segments) - 1,
        # Priceline "fuses" separately ticketed flights into one listing; those are self-transfer trips.
        "self_transfer": bool(listing.get("isFused")) or len(listing.get("proposalComponents") or []) > 1,
    }


def _gap(arrive, depart):
    """Minutes between two local times at the same airport."""
    try:
        a = datetime.datetime.fromisoformat(arrive)
        b = datetime.datetime.fromisoformat(depart)
    except ValueError:
        return None
    return int((b - a).total_seconds() // 60)


def _number(value):
    """Priceline sends some numbers as text ("1955")."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
