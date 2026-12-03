# Flight Board

The website (your domain, behind a password) lists the **4 cheapest round trips on one route for every day you could
leave in the next 12 months**: leave that day and fly back 8 to 10 days later (`stay_days` in `flights.json`), economy,
one adult. Prices are the round-trip total in Canadian dollars with all taxes and fees included. Pick a month at the
top: a calendar shows every day with its cheapest round trip (the month's cheapest days in green); tap a day to see its
round trips. A new search starts every hour.

Each round trip shows both ways, there and back: the departure, every layover (city, airport and how long), the
arrival, the total time and time in the air, and the flight numbers. It also shows the trip's length, the time on the
ground at the destination, and every trusted seller's price. Each price links to Google Flights' booking page for that
exact round trip, which lists the airline and each travel site with a button through to them. Each day also shows
Google's lowest calendar fare for each return date (any seller), linked to Google Flights' results for those dates.

- **The route** is set in `flights.json` (`from` and `to`). To keep it out of this public repository and its public
  run logs, delete those two lines and add a repository secret `FLIGHT_ROUTE` instead (*Settings* → *Secrets and
  variables* → *Actions* → *New repository secret*), written like `YUL Montreal, LHR London`; on a PC, put `from` and
  `to` in `flights.local.json`.
- **What counts:** the whole round trip on one ticket, or two tickets with one for each way (Google's "separate
  tickets", e.g. Delta there and Cathay Pacific back), sold by the airline itself or a well-known travel site (Expedia,
  CheapOair, FlightHub, JustFly, Priceline, Trip.com and the like; the list is in `flightboard/sellers.py`). Each way is
  then still one ticket with bags checked through, so you never check in again at a layover. A two-ticket trip shows
  both tickets' prices, and a ticket billed in another currency (Nepali rupees, say) is marked, since its CAD price is
  Google's conversion.
- **Left out,** on the way there or back: self-transfer trips (separate tickets within one way, where you collect your
  bags and check in again, as budget sites such as Kiwi.com sell), layovers that change airports (land at Shanghai
  Pudong, leave from Hongqiao), layovers that switch to a domestic flight in a country you're only passing through
  (Shanghai to Kunming means entering China and re-checking bags, even on one ticket; see `flightboard/sellers.py`), and
  fares only offered by smaller agencies (they're named in small print under the trip, not counted).
- **Where fares come from:** Google Flights, which shows the airlines' own prices and the travel sites that sell each trip.
  Expedia, CheapOair, Priceline and most other travel sites block automated searches (Priceline turns away every search
  from GitHub's servers), so they're covered through Google's list of sellers rather than read directly.
- **Prices** are what the seller charges for the whole round trip, taxes and fees included (Google Flights is searched
  in Canadian dollars and always shows the total). Checked bags and seat choice can cost extra on some fares; the fare
  name is shown under each price.
- **How often:** a search starts every hour on the hour and takes up to about 50 minutes. It re-checks each month's two cheapest
  pairs of dates every hour, other days once a day, and any pair of dates as soon as its calendar fare moves. Filling in
  every day of 12 months takes about 2,500 Google requests, so the first full fill takes several hourly searches (the
  months fill side by side, cheapest days first); until then a day not searched yet shows Google's calendar fare in
  grey. How it decides what to check is described at the top of `flightboard/scan.py`.
- **U.S. connections** are kept but flagged: going, U.S. customs is done at Toronto Pearson before boarding; coming home
  through a U.S. airport means U.S. customs there (bags off and on again) and security again, even on one ticket.
- **Badges:** NEW (made the board in the last day) and price moves since the flight was last seen. Each month also shows
  how its cheapest fare moved in the last day.
- Other settings in `flights.json`: the trip length (`stay_days`), how many months, how many round trips per day
  (`per_day`), refresh intervals, request pacing and limits. Changing the route or the trip length starts the saved
  results over.

The site used to show the SUV Price Board; that's switched off (see [the end of this page](#suv-price-board-switched-off)).

## Make the flight search start on the hour (one-time, recommended)

GitHub's own schedule often starts runs late or skips them, so the website starts the search itself at the top of every
hour. It needs a GitHub token that may start workflows in this repository and nothing else:

1. github.com → profile photo → *Settings* → *Developer settings* → *Personal access tokens* → *Fine-grained tokens* →
   *Generate new token*. Name it `flight board`, pick an *Expiration* (up to a year; note when to renew it), and under
   *Repository access* choose *Only select repositories* → this repository.
2. *Permissions* → *Repository permissions* → *Actions* → **Read and write**. Nothing else is needed.
   *Generate token*, then copy the token GitHub shows once: a long code that starts with `github_pat_` (not the name
   you gave it).
3. In this repository: *Settings* → *Secrets and variables* → *Actions*. Click the pencil next to `GH_DISPATCH_TOKEN`
   (or *New repository secret* with that name), paste the token and save.
4. *Actions* → *Deploy site* → *Run workflow*. Its last step checks the token: "GH_DISPATCH_TOKEN works" means the search
   now starts at :00 every hour; a red error names what to fix. Without a working token the search still runs on
   GitHub's schedule, just less reliably, and the board says so at the top. When the token expires, make a new one and
   repeat steps 3 and 4.

Search right now: *Actions* → *Flight search* → *Run workflow*. On a PC: `python flights.py --force` writes
`flights.html` (open it in a browser); `python flights.py --render-only` rebuilds the page from saved results.

## Website (password-protected, runs 24/7)

Everything runs in the cloud; no PC needs to be on.

- **Site:** a Cloudflare Worker (`site/worker.js`) serves your domain. Visitors get a password page; the right password
  sets a 30-day sign-in cookie, and changing the password signs everyone out. Search engines are told not to index it.
- **Searches:** GitHub Actions (`.github/workflows/flights.yml`) runs `flights.py` every hour, then `cloud_sync.py`
  stores the new board and the search's saved results in the site's Cloudflare KV storage.
- **Deploys:** `.github/workflows/deploy-site.yml` publishes the Worker. It runs when `site/` changes, or by hand. It also
  gives the Cloudflare account a workers.dev subdomain if it has none, because Cloudflare only runs the site's hourly
  timer on accounts with one (nothing is served there; the site stays on your domain).

### One-time setup (works from a phone browser)

1. **Cloudflare API token.** dash.cloudflare.com → profile icon → *My Profile* → *API Tokens* → *Create Token* →
   *Edit Cloudflare Workers* template. Set *Account Resources* to your account and *Zone Resources* to your domain,
   then *Continue to summary* → *Create Token*, and copy the token (it's shown once).
2. **Cloudflare account ID.** On dash.cloudflare.com, open your domain; the *Account ID* is in the right-hand column
   (or *Workers & Pages* → right-hand column). Copy it.
3. **GitHub settings.** In this repo: *Settings* → *Secrets and variables* → *Actions*.
   - *Secrets* tab → *New repository secret*: `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, and `BOARD_PASSWORD`
     (the password you'll type to see the board).
   - *Variables* tab → *New repository variable*: `BOARD_DOMAIN` (e.g. `mycarboard.com`).
4. **Deploy.** *Actions* → *Deploy site* → *Run workflow*. Then *Actions* → *Flight search* → *Run workflow*.
   About 20 minutes later (the first search is the longest), open your domain and sign in.

### Later

- Change the password: update the `BOARD_PASSWORD` secret, then run *Deploy site* again.
- GitHub pauses scheduled workflows in public repos after 60 days without activity; the weekly keep-alive job in
  `flights.yml` prevents that. If GitHub ever emails that the schedule was disabled, re-enable it under *Actions*.

## Files

- `flights.py`: one flight search (writes `flights.html`). `flightboard/`: the Google Flights reader (`google.py`), the
  seller rules (`sellers.py`), the search itself (`scan.py`) and the page.
- `flights.json`: the route and the search settings.
- `data/flights_state.json`: the flight search's saved results. `logs/flights.log`: what each search did.
- `site/`: the website (a Cloudflare Worker). `cloud_sync.py`: moves files to and from the site's storage.

## SUV Price Board (switched off)

Until December 2026 the site showed this board instead. It's switched off: the site shows the flight board, and the
scan no longer runs on a schedule. The code is all still here, and *Actions* → *Scan listings* → *Run workflow* still
runs a scan (the site just doesn't show the result). To put it back on the site, restore the `/` page in `site/worker.js`
and the schedule in `.github/workflows/scan.yml` from the git history.

A board of every Canadian listing for ten SUVs (2025 and 2026 Tucsons, CR-Vs and CX-5s), refreshed every 15 minutes
while it was on:

| Column | What counts |
| --- | --- |
| 2025 Tucson Preferred w/ Panoramic Sunroof (gas) | Preferred trim with proof of the sunroof: Trend package, "panoramic"/"sunroof" in the title, Trend/SEL Convenience trim code, or a Preferred-with-Trend VIN (5NMJC…/3KMJC…) |
| 2025 Tucson Hybrid N Line | N Line hybrids (the lowest 2025 hybrid trim in Canada; panoramic sunroof is standard). Hybrids labelled "SEL Convenience" by US VIN decoders are shown as likely (?) because that VIN series also covers some Ultimates |
| 2026 Tucson Hybrid Ultimate (not plug-in) | Ultimate trim, regular hybrid. The plug-in hybrid, which Canada only gets as an Ultimate, is left out. Where a site gives the VIN, its 8th character settles it (1 = hybrid, 2 = plug-in); otherwise the ad must say hybrid. There's no gas 2026 Ultimate, so an Ultimate whose ad says neither shows as likely (?) |
| 2025 CR-V EX-L Hybrid | EX-L trim, hybrid (or fuel not stated; EX-L is hybrid-only in Canada) |
| 2025 CR-V Sport (gas) | Sport trim, gas engine (not Sport Hybrid / Sport Touring) |
| 2026 CR-V EX-L Hybrid | The same rule for the 2026 CR-V (EX-L is still hybrid-only in Canada) |
| 2026 CR-V Sport (gas) | The same rule for the 2026 CR-V (not Sport Hybrid, TrailSport Hybrid or Touring Hybrid) |
| 2026 CR-V Touring Hybrid | Touring trim, hybrid (or fuel not stated; the Touring is hybrid-only in Canada). Not the US Sport Touring |
| 2025 CX-5 GT | GT trim (every 2025 GT has the power moonroof). Not Kuro, Sport Design, Suna or Signature |
| 2026 CX-5 GT w/ Panoramic Sunroof | GT trim with proof of the panoramic roof, a $2,000 GT option and the 2026 CX-5's only sunroof: roof wording or the Premium Package (which requires the roof) in the title, either one named in the description, or the Premium Package ticked in the listing's options. A plain "sunroof" in the description or a ticked sunroof box shows as likely (?). On CarGurus, whose sunroof tick is often wrong on these, only GTs ticked with the Premium Package are read |

Rows are cities, cells are prices, and every price links to the original ad. The same car posted on several sites shows once, at its
lowest price, with a link per site (AT = AutoTrader.ca, CG = CarGurus.ca, KJ = Kijiji, CP = Carpages.ca, DLR = the dealer's own website).

### Dealer websites (DLR)

Dealers sometimes price a car lower on their own website than in their AutoTrader or Kijiji ad, so the board also reads the
inventory on the websites of Ontario's new-car dealers of every brand: the board's cars new, demo and used at dealers of their
make, and used at every other dealer (a Subaru or Toyota dealer with a traded-in Tucson, say). A DLR link's tooltip
names the dealer.

- The dealers are listed in `carboard/dealers.json`: Kia's and Hyundai's from the brands' own dealer locators, the other brands'
  from Auto123's dealer directory, plus every Ontario dealer (independents included) that was advertising a 2025 Tucson, CR-V or
  Sportage on AutoTrader when the list was built. Each website was found from the dealer's email or name and checked against its
  phone number, or its name and city; dealers whose website couldn't be found were left out. To add or fix one, edit its line;
  leave `platform` empty and the scan works it out.
- Dealer sites run on a handful of website platforms. The board reads the three most common in Ontario (D2C Media, SM360 and
  Convertus). Sites behind a bot check (Cloudflare and the like), and sites on other platforms, are skipped; the Sources panel says
  how many sites were read and why the rest weren't. Skipped sites are looked at again every few hours.
- Other independent used-car lots aren't listed (there's no directory of their websites); most of them post their cars on the
  sites above.
- Dealer sites are scanned at most once an hour (`scan_every_minutes`), not every 15 minutes.
- A dealer site that fails to load keeps its cars on the board for up to 2 days.

### Use it on a PC

- Open `board.html` in your browser. It reloads itself after each scheduled refresh.
- The refresh runs as the Windows scheduled task **SUV Price Board** (`install_schedule.ps1` creates it, `uninstall_schedule.ps1` removes it).
  It only runs while you're signed in; a run missed while the PC slept happens on wake.
- Run a refresh by hand: `python run.py` (add `--dump` to save every scanned ad and its match decision to `data/last_scan.json`).
- Rebuild the page without scanning, e.g. after changing `home`: `python run.py --render-only`.

### Settings (`config.json`)

- `home`: city used for the distance column and the "Nearest first" sort (set it in `config.local.json` or `BOARD_HOME`).
- `refresh_minutes`: re-run `install_schedule.ps1` after changing it.
- `price_floor` / `price_ceiling`: prices outside this range are treated as "no price" (placeholders like $1, payment-only ads).
- `remove_after_missed_runs`: how many complete scans in a row must miss an ad before it leaves the board.
- `sources`: switch individual sites off.
- `scan_every_minutes`: scan a source less often than every run, e.g. `{"dealers": 60}` reads the dealer websites at most hourly.

### Files

- `run.py`: one refresh (scan, match, update history, write `board.html`).
- `carboard/sources/`: one module per site. `carboard/targets.py`: the matching rules. `carboard/dealers.json`: the Ontario dealers.
- `data/state.json`: listing history (first seen, price changes). `data/geocache.json`: city coordinates.
- `logs/run.log`: what each run did, including any site that failed.
- Your home city lives in the `BOARD_HOME` variable (or `config.local.json` on a PC), not in the public code.
- **Carpages** is switched off (`config.json`): its bot shield blocks cloud servers. Most of its cars are also on the other sites.

Sites not covered: Facebook Marketplace (needs a login), Clutch.ca, websites of dealers outside Ontario and of independent used-car
lots (their cars are syndicated to the sites above), Canada Drives (no longer lists its own inventory).
