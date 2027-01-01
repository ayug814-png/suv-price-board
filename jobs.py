"""Searches for jobs and draws the board.

    python jobs.py            # search, unless a search already ran in this 4-hour slot
    python jobs.py --force    # search now
    python jobs.py --page     # only draw the page again, from the last search

What it remembers between searches is in data/jobs_state.json, and the board is jobs.html. On the website both live in
Cloudflare's storage (see cloud_sync.py). The settings are at the top of jobboard/rules.py, and the sites in jobboard/sources.py.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from jobboard import alerts, page, search
from jobboard.web import Failed, Web

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "data" / "jobs_state.json"
MAIL = ROOT / "data" / "mail"  # job alert emails that came in since the last search, one file each
BOARD = ROOT / "jobs.html"


def slot(moment):
    """Which 4-hour stretch a moment falls in. The site and GitHub's own schedule both start searches; one per slot is enough."""
    return int(moment.timestamp() // (page.EVERY * 3600))


def main(options):
    if set(options) - {"--force", "--page"}:
        sys.exit(__doc__)
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    now = datetime.now(timezone.utc)
    mail = {}
    if "--page" not in options:
        if "--force" not in options and state.get("searched") and slot(search.when(state["searched"])) == slot(now):
            print("A search already ran in this 4-hour slot.")
            return
        mail = {path: alerts.read(path.read_bytes()) for path in sorted(MAIL.glob("*.eml"))}
        try:
            state["board"] = search.search(state, Web(), now, mail=list(filter(None, mail.values())))
        except Failed as e:
            sys.exit(f"The search failed: {e}")
        shown = state["board"]
        print(f"On the board: {len(shown['show'])}; probably paid too little: {len(shown['maybe'])}; left out for experience: {shown['years']}, pay: {shown['pay']}, closed: {shown['closed']}; skipped from alert emails: {len(shown['skipped'])}")
    elif not state.get("board"):
        sys.exit("There's no earlier search to draw the page from.")
    save(STATE, json.dumps(state, ensure_ascii=False, separators=(",", ":")))
    save(BOARD, page.render(state, now))
    for path, email in mail.items():
        if not email or email["jobs"] is not None:  # one that couldn't be read stays for a later version of alerts.py
            path.unlink()


def save(path, text):
    """Write a file in one go, so a crash halfway never leaves half a file."""
    path.parent.mkdir(exist_ok=True)
    part = path.with_suffix(".tmp")
    part.write_text(text, encoding="utf-8")
    part.replace(path)


if __name__ == "__main__":
    main(sys.argv[1:])
