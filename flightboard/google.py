"""Google Flights, read the way its own pages read it (no sign-in needed).

    calendar()  the cheapest fare on every day of a window of about two months, in one request
    day()       every flight on one day, from the results page: times, layovers, total time and Google's lowest price
    sellers()   who sells one flight and for how much: the airline itself and travel sites such as Expedia, CheapOair,
                FlightHub or JustFly (the "Booking options" list on Google Flights)

Prices are in Canadian dollars for one adult in economy, one way.
"""
import base64
import json
import re

from carboard.http import FetchError

HOME = "https://www.google.com"
LOCALE = "hl=en&gl=CA&curr=CAD"
RPC = HOME + "/_/FlightsFrontendUi/data/travel.frontend.flights.FlightsFrontendService/{}?" + LOCALE
RESULTS = re.compile(r"AF_initDataCallback\(\{key: 'ds:1', hash: '\d+', data:(.*?), sideChannel: \{\}\}\);</script>", re.S)
SELF_TRANSFER_WORDS = ("self transfer", "self-transfer", "separate ticket")


# ---- links: the "tfs" parameter is a small protobuf message, base64-encoded ----

def _varint(n):
    out = b""
    while True:
        byte, n = n & 0x7F, n >> 7
        if not n:
            return out + bytes([byte])
        out += bytes([byte | 0x80])


def _message(number, payload):
    return _varint(number << 3 | 2) + _varint(len(payload)) + payload


def _text(number, text):
    return _message(number, text.encode())


def _number(number, value):
    return _varint(number << 3) + _varint(value)


def tfs(origin, dest, date, flights=()):
    """One adult, economy, one way; `flights` (segments) picks one exact itinerary, as on a booking page."""
    leg = _text(2, date)
    for f in flights:
        leg += _message(4, _text(1, f["from"]) + _text(2, f["dep"][:10]) + _text(3, f["to"]) + _text(5, f["airline"]) + _text(6, f["number"]))
    leg += _message(13, _text(2, origin)) + _message(14, _text(2, dest))
    info = _message(3, leg) + _number(8, 1) + _number(9, 1) + _number(19, 2)
    return base64.urlsafe_b64encode(info).decode().rstrip("=")


def search_url(origin, dest, date):
    return f"{HOME}/travel/flights?tfs={tfs(origin, dest, date)}&{LOCALE}"


def booking_url(origin, dest, date, flights):
    """Google Flights' booking page for one itinerary: today's price at every site that sells it, each with a button
    that continues to that site."""
    return f"{HOME}/travel/flights/booking?tfs={tfs(origin, dest, date, flights)}&{LOCALE}"


# ---- requests ----

def _filters(origin, dest, date, selected=None):
    leg = [[[[origin, 0]]], [[[dest, 0]]], None, 0, None, None, date, None, selected, None, None, None, None, None, 3]
    return [None, None, 2, None, [], 1, [1, 0, 0, 0], None, None, None, None, None, None, [leg], None, None, None, 1]


def _rpc(fetcher, name, request):
    body = json.dumps([None, json.dumps(request, separators=(",", ":"))], separators=(",", ":"))
    text = fetcher.post(RPC.format(name), {"f.req": body}, accept="*/*")
    payloads = []
    for line in text.splitlines():  # a ")]}'" guard line, then JSON chunks; 'wrb.fr' entries carry the answer
        line = line.strip()
        if not line.startswith("[["):
            continue
        try:
            chunk = json.loads(line)
        except ValueError:
            continue
        for entry in chunk:
            if isinstance(entry, list) and len(entry) > 2 and entry[0] == "wrb.fr" and isinstance(entry[2], str):
                payloads.append(json.loads(entry[2]))
    if not payloads:
        raise FetchError(f"Google Flights {name}: " + ("request refused" if "ErrorResponse" in text else "no answer"))
    return payloads


def calendar(fetcher, origin, dest, start, end):
    """{'2027-01-20': 861, ...}: the lowest fare Google knows for each day from start to end (up to ~60 days)."""
    prices = {}
    for payload in _rpc(fetcher, "GetCalendarGraph", [None, _filters(origin, dest, start), [start, end]]):
        for row in _at(payload, 1) or []:
            price = _at(row, 2, 0, 1)
            if isinstance(_at(row, 0), str) and isinstance(price, (int, float)):
                prices[row[0]] = price  # later chunks refine earlier ones
    return prices


def day(fetcher, origin, dest, date):
    """Every itinerary on the day's results page that has a price."""
    html = fetcher.get(search_url(origin, dest, date) + "&tfu=EgQIABABIgA")
    match = RESULTS.search(html)
    if not match:
        if "unusual traffic" in html or "/sorry/" in html:
            raise FetchError("HTTP 429 (Google's unusual-traffic page)")
        raise FetchError("Google Flights results page came back without results")
    data = json.loads(match.group(1))
    items = []
    for block in (_at(data, 2), _at(data, 3)):
        items += _at(block, 0) or []
    flights = []
    for item in items:
        flight = _itinerary(item)
        if flight:
            flights.append(flight)
    return flights


def sellers(fetcher, origin, dest, date, flights):
    """The booking options for one itinerary: [{name, code, airline, price, fare, site, tickets, covers}]."""
    selected = [[f["from"], f["dep"][:10], f["to"], None, f["airline"], f["number"]] for f in flights]
    options = []
    for payload in _rpc(fetcher, "GetBookingResults", [None, _filters(origin, dest, date, selected)]):
        groups = _at(payload, 1)
        if not isinstance(groups, list):
            continue
        for group in groups[:2]:
            for option in group if isinstance(group, list) else []:
                parsed = _option(option)
                if parsed:
                    options.append(parsed)
    return options


# ---- parsing ----

def _at(value, *path):
    for i in path:
        if not isinstance(value, list) or not -len(value) <= i < len(value):
            return None
        value = value[i]
    return value


def _stamp(date, time):
    """[2027, 1, 20] and [18] or [20, 4] -> '2027-01-20T18:00' / '2027-01-20T20:04' (local time at the airport)."""
    if not date or len(date) < 3:
        return None
    hour = (_at(time, 0) or 0) if time else 0
    minute = (_at(time, 1) or 0) if time else 0
    return f"{date[0]:04d}-{date[1]:02d}-{date[2]:02d}T{hour:02d}:{minute:02d}"


def _itinerary(item):
    info, price = _at(item, 0), _at(item, 1, 0, 1)
    if not isinstance(info, list) or not isinstance(price, (int, float)):
        return None
    segments = []
    for s in _at(info, 2) or []:
        flight = _at(s, 22) or []
        segments.append({
            "from": _at(s, 3), "from_name": _at(s, 4), "to": _at(s, 6), "to_name": _at(s, 5),
            "dep": _stamp(_at(s, 20), _at(s, 8)), "arr": _stamp(_at(s, 21), _at(s, 10)),
            "minutes": _at(s, 11), "airline": _at(flight, 0), "number": _at(flight, 1),
            "airline_name": _at(flight, 3), "operator": _at(s, 2) or None, "aircraft": _at(s, 17),
        })
    if not segments or any(not (s["from"] and s["to"] and s["dep"] and s["arr"] and s["airline"] and s["number"]) for s in segments):
        return None
    layovers = []
    for stop in _at(info, 13) or []:
        layovers.append({"minutes": _at(stop, 0), "at": _at(stop, 1), "leave_from": _at(stop, 2),
                         "name": _at(stop, 4), "city": _at(stop, 5), "leave_name": _at(stop, 6)})
    blob = json.dumps(item).lower()
    return {
        "price": price,
        "airlines": [name for name in _at(info, 1) or [] if isinstance(name, str)],
        "segments": segments,
        "layovers": layovers,
        "minutes": _at(info, 9),
        "stops": _at(info, 10),
        "self_transfer": any(word in blob for word in SELF_TRANSFER_WORDS),
    }


def _option(option):
    """One row of the booking options. A row naming more than one seller is a trip split over separate tickets."""
    tickets = _at(option, 1)
    if not isinstance(tickets, list) or not tickets or not isinstance(_at(tickets, 0, 1), str):
        return None
    price = _at(option, 7, 0, 1)
    return {
        "code": _at(tickets, 0, 0),
        "name": _at(tickets, 0, 1),
        "airline": bool(_at(tickets, 0, 3)),
        "price": price if isinstance(price, (int, float)) else None,
        "fare": _at(option, 21, 3) if isinstance(_at(option, 21, 3), str) else None,
        "site": _at(option, 5, 0) if isinstance(_at(option, 5, 0), str) else None,
        "tickets": len(tickets),
        "covers": len(_at(option, 3) or []),
    }
