"""Polite web requests.

Every request says it comes from a robot, waits its turn (one request at a time per site, with a pause in between) and
obeys the site's robots.txt. A site that turns robots away is left alone: the board's Sources list says so.
"""
import gzip
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "SudburyJobBoard/1.0 (personal job search; runs every 4 hours)"
ROBOT_NAME = "sudburyjobboard"
PAUSE = 1.5  # seconds between two requests to the same site, unless its robots.txt asks for more
LONGER = {"ca.trabajo.org": 4}  # sites that asked for fewer requests (HTTP 429)
TIMEOUT = 30


class Blocked(Exception):
    """The site doesn't want robots here (robots.txt, a bot check or HTTP 401/403/429)."""


class TooMany(Blocked):
    """The site asked this robot to slow down (HTTP 429), so it gets no more requests in this search."""


class Failed(Exception):
    """The request didn't work: the site is down, slow, or the page is gone."""


class Gone(Failed):
    """The page no longer exists (HTTP 404 or 410), as when an ad has been taken down."""


class Robots:
    """The rules in one robots.txt that apply to us. As in RFC 9309, the longest matching rule wins; Allow wins a tie."""

    def __init__(self, text=""):
        groups, agents, rules, delay, listing_agents = [], [], [], None, True
        for line in text.splitlines():
            field, _, value = line.split("#", 1)[0].partition(":")
            field, value = field.strip().lower().lstrip("\ufeff"), value.strip()
            if field == "user-agent":
                if not listing_agents:
                    groups.append((agents, rules, delay))
                    agents, rules, delay, listing_agents = [], [], None, True
                agents.append(value.lower())
            elif field in ("allow", "disallow") and agents:
                listing_agents = False
                if value:  # "Disallow:" with nothing after it forbids nothing
                    rules.append((field == "allow", value))
            elif field == "crawl-delay" and agents:
                listing_agents = False
                try:
                    delay = float(value)
                except ValueError:
                    pass
        groups.append((agents, rules, delay))
        ours = [g for g in groups if any(a != "*" and a in ROBOT_NAME for a in g[0] if a)]
        ours = ours or [g for g in groups if "*" in g[0]]
        self.rules = [(allow, len(path), self._pattern(path)) for g in ours for allow, path in g[1]]
        self.delay = max([g[2] for g in ours if g[2] is not None], default=0)

    @staticmethod
    def _pattern(path):
        end = path.endswith("$")
        body = ".*".join(re.escape(part) for part in (path[:-1] if end else path).split("*"))
        return re.compile(body + ("$" if end else ""))

    def allows(self, path):
        matches = [(length, allow) for allow, length, pattern in self.rules if pattern.match(path)]
        return max(matches)[1] if matches else True


class Web:
    def __init__(self, pause=PAUSE, log=print):
        self.pause = pause
        self.log = log
        self.requests = 0
        self._lock = threading.Lock()
        self._sites = {}

    def _site(self, host):
        with self._lock:
            return self._sites.setdefault(host, {"lock": threading.Lock(), "next": 0.0, "robots": None, "refusals": 0, "why": None,
                                                 "pause": max(self.pause, LONGER.get(host, 0) if self.pause else 0)})

    def text(self, url, **options):
        return self.fetch(url, **options).decode("utf-8", "replace")

    def json(self, url, headers=None, **options):
        body = self.text(url, headers={"Accept": "application/json", **(headers or {})}, **options)
        try:
            return json.loads(body)
        except ValueError:
            raise Failed(f"{host_of(url)} answered with something that isn't JSON")

    def fetch(self, url, headers=None, check_robots=True):
        parts = urllib.parse.urlsplit(url)
        site = self._site(parts.netloc)
        with site["lock"]:  # one request at a time per site
            if site["refusals"] >= 2:  # it's down, or doesn't want robots: leave it alone until the next search
                raise site["why"]
            if check_robots:
                if site["robots"] is None:
                    site["robots"] = self._robots(parts, site)
                if not site["robots"].allows(parts.path + (f"?{parts.query}" if parts.query else "")):
                    raise Blocked(f"{parts.netloc} asks robots to stay out")
            return self._request(url, headers or {}, site)

    def _robots(self, parts, site):
        try:
            text = self._request(f"{parts.scheme}://{parts.netloc}/robots.txt", {}, site).decode("utf-8", "replace")
        except Gone:
            return Robots()  # no robots.txt: no rules
        if text.lstrip("\ufeff \r\n\t").startswith("<"):
            return Robots()  # a web page in its place
        return Robots(text)

    def _request(self, url, headers, site):
        try:
            body = self._attempts(url, headers, site)
        except Gone:
            raise
        except (Blocked, Failed) as e:
            site["refusals"], site["why"] = site["refusals"] + (2 if isinstance(e, TooMany) else 1), e
            raise
        site["refusals"] = 0
        return body

    def _attempts(self, url, headers, site):
        for attempt in range(3):
            delay = max(site["pause"], min(site["robots"].delay, 15) if site["robots"] else 0)
            time.sleep(max(0.0, site["next"] - time.monotonic()))
            with self._lock:
                self.requests += 1
            try:
                request = urllib.request.Request(url, headers={
                    "User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-CA,en;q=0.9", "Accept-Encoding": "gzip", **headers})
                with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                    body = response.read()
                    if response.headers.get("Content-Encoding") == "gzip":
                        body = gzip.decompress(body)
                if looks_like_a_bot_check(body):
                    raise Blocked(f"{host_of(url)} shows a bot check")
                return body
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    raise TooMany(f"{host_of(url)} asked for fewer requests (HTTP 429)")
                if e.code in (401, 403):
                    raise Blocked(f"{host_of(url)} turns robots away (HTTP {e.code})")
                if e.code in (404, 410):
                    raise Gone(f"{host_of(url)}: page not found (HTTP {e.code})")
                if e.code < 500 and e.code not in (408, 425):
                    raise Failed(f"{host_of(url)} didn't accept the request (HTTP {e.code})")
                problem = f"HTTP {e.code}"
            except (urllib.error.URLError, http.client.HTTPException, OSError, EOFError) as e:
                problem = str(getattr(e, "reason", e)) or type(e).__name__
            finally:
                site["next"] = time.monotonic() + delay
            if attempt == 2:
                raise Failed(f"{host_of(url)} didn't answer ({problem})")
            time.sleep(4 * (attempt + 1))


def host_of(url):
    return urllib.parse.urlsplit(url).netloc.removeprefix("www.")


def looks_like_a_bot_check(body):
    start = body[:6000]
    return any(sign in start for sign in (b"Just a moment...", b"challenges.cloudflare.com", b"captcha-delivery",
                                          b"px-captcha", b"_Incapsula_Resource", b"Enable JavaScript and cookies to continue"))
