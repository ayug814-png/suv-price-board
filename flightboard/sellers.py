"""Which sellers count, and which trips are out.

A fare counts only when the airline itself or a well-known travel site sells it: the whole round trip as one ticket,
or as two tickets, one for the whole way there and one for the whole way back (Google's "separate tickets"; each way
is still one ticket, so bags are checked through and nobody leaves the airport at a layover). A ticket that covers only
part of one way would mean collecting bags and checking in again mid-journey, so those don't count. Smaller agencies
that turn up in Google's list (Ovago, Travomint, AranGrant and the like) aren't counted, and neither is Kiwi.com,
whose trips are usually separate tickets stitched together. Unknown sites stay out until added here.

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


def seller_name(o):
    """The board name of a ticket's seller when it counts (the airline, or a travel site we trust), else None."""
    return o["name"] if o["airline"] else trusted_site(o["code"], o["name"])


def usable_offers(options, there, back):
    """Google booking options for a round trip (`there` and `back`: the segments of each way) that count: one ticket
    for the whole trip, or one ticket each way, from sellers we trust. [{name, price, airline, fare, billed,
    tickets}], cheapest first, one row per seller (its cheapest fare); `tickets` lists the two tickets of a
    two-ticket round trip in travel order: [{name, price, way: "there"|"back", fare, billed}]."""
    ways = {"there": [f"{s['airline']}{s['number']}" for s in there], "back": [f"{s['airline']}{s['number']}" for s in back]}
    best = {}
    for o in options:
        if o["price"] is None:
            continue
        if o["tickets"] == 1:
            name = seller_name(o)
            if not name or (o["covers"] and o["covers"] < len(ways["there"]) + len(ways["back"])):
                continue
            offer = {"name": name, "price": o["price"], "airline": o["airline"], "fare": o["fare"], "billed": o.get("billed")}
        else:
            tickets = _one_per_way(o.get("parts") or [], ways)
            if not tickets:
                continue
            offer = {"name": " + ".join(t["name"] for t in tickets), "price": o["price"], "fare": None, "billed": None,
                     "airline": all(t["airline"] for t in tickets), "tickets": tickets}
        if offer["name"] not in best or offer["price"] < best[offer["name"]]["price"]:
            best[offer["name"]] = offer
    return sorted(best.values(), key=lambda s: (s["price"], "tickets" in s, not s["airline"], s["name"]))


def _one_per_way(parts, ways):
    """The tickets of a two-ticket row in travel order when there's one per way, each from a seller we trust, or None
    (a ticket covering only part of one way would mean checking in again mid-journey)."""
    if len(parts) != 2:
        return None
    tickets = []
    for way in ("there", "back"):
        part = next((p for p in parts if p["flights"] == ways[way]), None)
        name = part and seller_name(part)
        if not name or part["price"] is None:
            return None
        tickets.append({"name": name, "price": part["price"], "way": way, "airline": part["airline"],
                        "fare": part["fare"], "billed": part.get("billed")})
    return tickets


def other_offers(options):
    """Names of the sellers left out (shown in small print so nothing is hidden)."""
    names = []
    for o in options:
        for seller in [o] + (o.get("parts") or []):
            if o["price"] is None or seller["airline"] or trusted_site(seller["code"], seller["name"]):
                continue
            if seller["name"] not in names:
                names.append(seller["name"])
    return names
