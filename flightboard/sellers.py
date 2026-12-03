"""Which sellers count, and which trips are out.

A fare counts only when the airline itself or a well-known travel site sells the whole trip as one ticket. Smaller
agencies that turn up in Google's list (Ovago, Travomint, AranGrant and the like) aren't counted, and neither is
Kiwi.com, whose trips are usually separate tickets stitched together. Unknown sites stay out until added here.

Trips are out when a layover means leaving the airport and coming back in: changing airports, or changing to a
domestic flight inside a country you're only passing through (landing in Shanghai to fly on to Kunming means going
through Chinese immigration and checking your bags in again, even on one ticket).
"""
import re

# Normalised name (letters and digits only) -> name shown on the board.
TRUSTED = {
    "expedia": "Expedia", "cheapoair": "CheapOair", "onetravel": "OneTravel", "priceline": "Priceline",
    "flighthub": "FlightHub", "justfly": "JustFly", "flightnetwork": "Flight Network", "travelocity": "Travelocity",
    "orbitz": "Orbitz", "cheaptickets": "CheapTickets", "hotwire": "Hotwire", "ebookers": "ebookers",
    "bookingcom": "Booking.com", "tripcom": "Trip.com", "mytrip": "Mytrip", "gotogate": "Gotogate",
    "edreams": "eDreams", "opodo": "Opodo", "kayak": "KAYAK", "aircanadavacations": "Air Canada Vacations",
}
NEVER = ("kiwi", "budgetair")


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def trusted_site(code, name):
    """The board name for a travel site we trust, or None."""
    for value in (_norm(code), _norm(name)):
        if any(value.startswith(bad) for bad in NEVER):
            return None
        for key, label in TRUSTED.items():
            if value == key or value.startswith(key):
                return label
    return None


# Countries where routes like this one sometimes change to a domestic flight: arriving from abroad and flying on
# within the country means entering it. (Elsewhere a stop is either international or an airport change.)
DOMESTIC_HUBS = {
    "China": "PEK PKX PVG SHA CAN SZX CTU TFU KMG XIY CKG HGH WUH NKG XMN CSX TAO SHE DLC HRB TSN CGO TNA FOC NNG KWE "
             "HAK SYX URC LHW LXA JJN NGB WNZ KHN TYN HET INC XNN",
    "India": "DEL BOM BLR MAA CCU HYD AMD COK GOI GOX PNQ JAI LKO VNS PAT BBI GAU IXB TRV CCJ IXC SXR ATQ NAG IDR BDQ IXR",
}
COUNTRY = {code: country for country, codes in DOMESTIC_HUBS.items() for code in codes.split()}


def left_out(flight, origin, dest):
    """Why a trip doesn't count, or None: an airport change, or entering a country just to change planes."""
    if airport_change(flight):
        return "changes airports"
    for s in flight["segments"]:
        country = COUNTRY.get(s["from"])
        if country and COUNTRY.get(s["to"]) == country and country not in (COUNTRY.get(origin), COUNTRY.get(dest)):
            return f"enters {country} for a domestic flight"
    return None


def airport_change(flight):
    """True when a layover means getting yourself to another airport (e.g. land at PVG, leave from SHA)."""
    legs = flight["segments"]
    if any(a["to"] != b["from"] for a, b in zip(legs, legs[1:])):
        return True
    # Saved flights keep only their segments, so the check above is the one that applies to them.
    return any(stop.get("leave_from") and stop.get("at") and stop["leave_from"] != stop["at"]
               for stop in flight.get("layovers") or [])


def usable_offers(options, segment_count):
    """Google booking options that are one ticket for the whole trip from a seller we trust:
    [{name, price, airline, fare}], cheapest first, one row per seller (its cheapest fare)."""
    best = {}
    for o in options:
        if o["price"] is None or o["tickets"] != 1 or (o["covers"] and o["covers"] < segment_count):
            continue
        name = o["name"] if o["airline"] else trusted_site(o["code"], o["name"])
        if not name:
            continue
        if name not in best or o["price"] < best[name]["price"]:
            best[name] = {"name": name, "price": o["price"], "airline": o["airline"], "fare": o["fare"]}
    return sorted(best.values(), key=lambda s: (s["price"], not s["airline"], s["name"]))


def other_offers(options):
    """Names of the sellers left out (shown in small print so nothing is hidden)."""
    names = []
    for o in options:
        if o["price"] is None or o["airline"] or trusted_site(o["code"], o["name"]):
            continue
        if o["name"] not in names:
            names.append(o["name"])
    return names
