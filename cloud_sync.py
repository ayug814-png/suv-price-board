"""Moves the board's files to and from the site's Cloudflare KV storage. The GitHub workflows run it:

    python cloud_sync.py pull             # fetch what earlier searches remembered, and new job alert emails
    python cloud_sync.py push             # store the new memory and the new board, and delete the emails that were read
    python cloud_sync.py configure-site   # point site/wrangler.toml at the storage and BOARD_DOMAIN, before deploying
    python cloud_sync.py workers-subdomain   # make sure Cloudflare can run the site's timer, before deploying

Needs CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID in the environment (and BOARD_DOMAIN for configure-site).
"""
import hashlib
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PULLED = DATA / ".pulled.json"
MAIL = DATA / "mail"
NAMESPACE = "suv-price-board"  # the storage's name on Cloudflare, from the site's first version
API = os.environ.get("CLOUDFLARE_API_BASE", "https://api.cloudflare.com/client/v4")
STATE = "jobs_state.json"
# In push order: the memory first, so the board never shows something the next search doesn't know about.
FILES = {STATE: DATA / STATE, "jobs.html": ROOT / "jobs.html"}


def api(method, path, body=None, content_type="application/json"):
    request = urllib.request.Request(
        f"{API}/accounts/{os.environ['CLOUDFLARE_ACCOUNT_ID'].strip()}{path}",
        data=body,
        method=method,
        headers={"Authorization": f"Bearer {os.environ['CLOUDFLARE_API_TOKEN'].strip()}", "Content-Type": content_type},
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as e:
            if e.code == 404 and method == "GET":
                return None
            if e.code < 500 or attempt == 3:
                raise SystemExit(f"Cloudflare API {method} {path} failed: HTTP {e.code} {e.read()[:300]!r}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == 3:
                raise SystemExit(f"Cloudflare API {method} {path} failed: {e}")
        time.sleep(5 * (attempt + 1))


def namespace_id():
    """The board's KV namespace, created the first time it's needed."""
    page = 1
    while True:
        listing = json.loads(api("GET", f"/storage/kv/namespaces?per_page=100&page={page}"))
        for namespace in listing["result"]:
            if namespace["title"] == NAMESPACE:
                return namespace["id"]
        if page >= (listing.get("result_info") or {}).get("total_pages", 1):
            break
        page += 1
    created = json.loads(api("POST", "/storage/kv/namespaces", json.dumps({"title": NAMESPACE}).encode()))
    print(f"created KV namespace {NAMESPACE}")
    return created["result"]["id"]


def value_path(namespace, name):
    return f"/storage/kv/namespaces/{namespace}/values/{urllib.parse.quote(name, safe='')}"


def pull():
    DATA.mkdir(exist_ok=True)
    MAIL.mkdir(exist_ok=True)
    namespace, hashes = namespace_id(), {}
    body = api("GET", value_path(namespace, STATE))
    if body is None:
        print(f"{STATE}: none stored yet (first search)")
    else:
        FILES[STATE].write_bytes(body)
        hashes[STATE] = hashlib.sha256(body).hexdigest()
        print(f"{STATE}: {len(body):,} bytes")
    # Job alert emails, which site/worker.js stores as they come in.
    names = [key["name"] for key in json.loads(api("GET", f"/storage/kv/namespaces/{namespace}/keys?prefix=mail%2F"))["result"]]
    names = [name for name in names if re.fullmatch(r"mail/[\w-]+", name)]
    for name in names:
        mail_file(name).write_bytes(api("GET", value_path(namespace, name)) or b"")
    print(f"job alert emails: {len(names)}")
    if latest := json.loads(api("GET", value_path(namespace, "latest_email.json")) or "null"):
        domain = latest["from"].rpartition("@")[2]  # anyone can read this log, so it names no one else
        sender = domain if re.fullmatch(r"(?:[\w.-]+\.)?(?:google|indeed|linkedin)\.com", domain) else "someone else"
        print(f"latest email: {latest['at']}, from {sender} ({latest['what']})")
    else:
        print("latest email: none yet")
    PULLED.write_text(json.dumps({"hashes": hashes, "mail": names}), encoding="utf-8")


def mail_file(name):
    return MAIL / f"{name.removeprefix('mail/')}.eml"


def push():
    namespace = namespace_id()
    pulled = json.loads(PULLED.read_text(encoding="utf-8")) if PULLED.exists() else {"hashes": {}, "mail": []}
    for name, path in FILES.items():
        if not path.exists():
            continue
        body = path.read_bytes()
        if pulled["hashes"].get(name) == hashlib.sha256(body).hexdigest():
            print(f"{name}: unchanged")
            continue
        api("PUT", value_path(namespace, name), body, "application/octet-stream")
        print(f"{name}: stored {len(body):,} bytes")
    done = [name for name in pulled["mail"] if not mail_file(name).exists()]  # jobs.py removes each email it has read
    for name in done:
        api("DELETE", value_path(namespace, name))
    if done:
        print(f"job alert emails: deleted {len(done)} that were read")
    PULLED.unlink(missing_ok=True)  # it only holds for the run that did the pull


def configure_site():
    """Fill the storage id and your domain into site/wrangler.toml (in the workflow's copy; never committed)."""
    domain = re.sub(r"^https?://|/.*$", "", os.environ["BOARD_DOMAIN"].strip().lower())
    domain = domain.removeprefix("www.")
    path = ROOT / "site" / "wrangler.toml"
    toml = path.read_text(encoding="utf-8").replace("REPLACE_WITH_KV_ID", namespace_id())
    routes = (f'routes = [\n  {{ pattern = "{domain}", custom_domain = true }},\n'
              f'  {{ pattern = "www.{domain}", custom_domain = true }},\n]')
    toml = re.sub(r"(?ms)^#? ?routes = \[.*?^#? ?\]", lambda _: routes, toml)
    if os.environ.get("GITHUB_REPOSITORY"):  # set by GitHub Actions; the Worker starts jobs.yml in this repository
        toml = toml.replace("REPLACE_WITH_REPO", os.environ["GITHUB_REPOSITORY"].strip())
    path.write_text(toml, encoding="utf-8")
    print(f"site will serve https://{domain} (and www.{domain})")


def workers_subdomain():
    """Cloudflare only runs a Worker's timers (the site starts the job search with one) on accounts that have a workers.dev
    subdomain. The dashboard creates it the first time someone opens Workers & Pages, so an account set up only through
    the API can lack it; register one then. Nothing is served there (wrangler.toml: workers_dev = false)."""
    try:
        found = api("GET", "/workers/subdomain")  # None when the account has none (HTTP 404)
        if found and (json.loads(found).get("result") or {}).get("subdomain"):
            print("the Cloudflare account has a workers.dev subdomain")
            return
        api("PUT", "/workers/subdomain", json.dumps({"subdomain": "board-" + secrets.token_hex(4)}).encode())
        print("gave the Cloudflare account a workers.dev subdomain, which the site's timer needs (the site itself stays on your domain only)")
    except SystemExit as e:
        print(f"::warning::Couldn't check the account's workers.dev subdomain ({e}). If the deploy then fails over cron "
              "schedules, open Workers & Pages once on dash.cloudflare.com (that creates one) and run Deploy site again.")


if __name__ == "__main__":
    actions = {"pull": pull, "push": push, "configure-site": configure_site, "workers-subdomain": workers_subdomain}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        sys.exit(__doc__)
    actions[sys.argv[1]]()
