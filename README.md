# Sudbury Job Board

A private page that lists mechanical engineering and design jobs in Greater Sudbury, Ontario. It searches 19 job sites and
employers' careers pages by itself every 4 hours.

## What it looks for

| Section | Job | Left out |
| --- | --- | --- |
| 1 | Mechanical Engineer | asks for 10 or more years of experience, or pays less than $90,000 |
| 2 | Intermediate Mechanical Engineer | the same |
| 3 | Mechanical Designer | pays less than $90,000 |
| 4 | Intermediate Mechanical Designer | the same |

- **Pay:** a job stays when its pay range reaches $90,000. The page marks ranges that start lower, and a checkbox hides them.
- **No pay in the ad:** the page gives an estimate from earlier posts for the same kind of job.
- **Experience:** a range counts by its low end, so "8 to 15 years" stays.

To change any of this, edit the settings at the top of `jobboard/rules.py`. The sites are at the bottom of `jobboard/sources.py`.
The board updates a few minutes after a change reaches `main`.

## How it runs

1. Every 4 hours, the website (a Cloudflare Worker, `site/`) starts the **Job search** workflow on GitHub.
2. The workflow runs `jobs.py`, which searches the sites and draws the page.
3. It stores the page in Cloudflare, where the Worker shows it to anyone with the password.

To search right away: **Actions > Job search > Run workflow**, and tick the box.

The search obeys each site's robots.txt and says that it's a robot. Sites that don't allow this, such as Indeed, LinkedIn and
Workopolis, are links on the page instead.

## Settings

These are under **Settings > Secrets and variables > Actions**.

| Name | Kind | What it is |
| --- | --- | --- |
| `BOARD_PASSWORD` | secret | the page's password |
| `BOARD_DOMAIN` | variable | the website's address |
| `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` | secrets | access to Cloudflare |
| `GH_DISPATCH_TOKEN` | secret | lets the website start the search (see below) |

After changing one, run **Actions > Deploy site > Run workflow**.

### Keep the searches on time

GitHub's own schedule often runs late, so the website starts the searches with `GH_DISPATCH_TOKEN`. If the board says it
couldn't start the last search, the token has probably expired:

1. On GitHub, click your picture at the top right, open **Settings > Developer settings > Personal access tokens >
   Fine-grained tokens**, and generate a new one. Give it access to this repository only, with **Actions: Read and write**.
2. In this repository, save it as the `GH_DISPATCH_TOKEN` secret (see the table above), then run **Deploy site**.

## On your own computer

It needs Python 3.13 and nothing else.

```
python jobs.py --force
python -m unittest discover -s tests -t .
```

The first makes `jobs.html`; the second runs the tests.
