"""US dollar to Canadian dollar rate from the Bank of Canada (its free daily rate, no key needed)."""
import json

VALET = "https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json?recent=1"


def usd_cad(fetcher):
    """(rate, date) of the latest daily rate, e.g. (1.3912, '2026-12-02')."""
    data = json.loads(fetcher.get(VALET, accept="application/json"))
    latest = data["observations"][-1]
    return float(latest["FXUSDCAD"]["v"]), latest["d"]
