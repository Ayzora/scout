# Scout

Give Scout a list of company domains. It researches each one and gives you back a row
per company, with the page and the sentence behind every claim.

Everything runs on your machine: the browser, the agent, the database. You bring an
Anthropic API key. A company costs about four cents and takes about two minutes, so
Scout gets through about thirty an hour, unattended.

```
legal_name             NORTHGATE HOLDINGS LTD.
trading_name           Northgate
registration_number    01234567            corroborated
legal_status           Private limited company (active)
headquarters_location  Unit 4, Lockhurst Lane, Coventry CV6 5NY
industry               SIC 32300, manufacture of sports goods
founded                Incorporated 1 November 2011
contact_email          hello@northgate.example
people                 4 directors, from the officer register
```

## Two ways to use it

**The dashboard** is the whole tool in a browser. Fill in a form, watch it work, read
the dossier, download the data. The model, the key, the sign-ins, archiving and
deleting are all there too.

**The command line** does the same things, and is what you want for scripting, long
lists and anything you intend to run on a schedule.

Both write to the same database, so a run you start in one shows up in the other.

## Install

```bash
git clone https://github.com/Ayzora/scout.git
cd scout
./scripts/install.sh        # Windows: .\scripts\install.ps1
```

That installs [uv](https://docs.astral.sh/uv/), Python 3.12, the packages and one
Chromium, and creates the database. Running it twice overwrites nothing.

```bash
uv run scout serve          # dashboard on http://127.0.0.1:8000
```

Open that address and paste your Anthropic API key into the box at the top right.
Scout writes it to `.env` for you. `uv run scout doctor` checks the install.

## 1. The dashboard

`uv run scout serve`, then <http://127.0.0.1:8000>. Everything Scout does is here:

| | |
|---|---|
| **New run** | domains, objectives, ideal customer, fields, register, depth |
| **Runs** | live progress and the page being read, then the dossier |
| **Dossier** | profile, people, evidence and trace, with the four exports |
| **Top right** | model and API key |
| **Connections** | sign in to LinkedIn so Scout can find people's profiles |
| **Archive** | archive, restore, delete, and reset the totals |

## 2. The command line

Every command here has an equivalent in the dashboard, so you can start on one and
finish on the other.

```bash
uv run scout research -d northgate.example \
  --objectives "who runs it, how big, what it sells, what changed recently" \
  --icp '{"sector": "UK manufacturing", "size": "50+ staff"}'

uv run scout research --csv leads.csv --objectives "..."   # needs a domain column
```

`--objectives` or `--icp` is required. Without a goal the planner has no reason to
prefer one fact over another, and an early run came back with thirteen overlapping
service descriptions and nobody who worked there. `--icp` is JSON, and each company is
scored 0 to 100 against it. `--exploratory` skips the check.

These don't call the API, so they cost nothing:

```bash
uv run scout verify --run 7              # recheck every quote against its page
uv run scout show --company-run 7        # the profile, with sources
uv run scout export --run 7 --out out.csv
uv run scout archive --run 7             # --restore undoes it
uv run scout delete --run 7              # irreversible, and it asks first
```

Archiving takes a run off the list. Deleting is only possible from the archive: the
money has already been spent and the findings are what it bought, so clearing the
screen is a different decision from destroying the work.

## What you get

Twenty-two fixed columns, the same for every company: `legal_name`, `trading_name`,
`website`, `registration_number`, `legal_status`, `regulator`, `headquarters_location`,
`country`, `contact_email`, `contact_phone`, `social_profiles`, `industry`,
`business_activities`, `products_services`, `employee_count`, `revenue`, `founded`,
`ownership`, `geographic_presence`, `target_markets`, `technology_signals`,
`recent_developments`.

Each exports with a second column naming the hosts it came from. A claim backed by two
independent sources, one of them a register or the company itself, is marked
corroborated, which is about 11% of claims. Anything that fits no column goes in
`extras_json` rather than being dropped. People are stored separately with their role,
any profile linked for them, and the page that published them.

Every citation also records whether Scout actually opened that page. A claim taken from
a search result while the site itself refused the request is marked **not opened**: a
register citation nobody could open is the most convincing row a dossier can carry and
the least supported.

Four formats, from the dashboard or the command line: `xlsx` to read and hand on, `csv`
for a CRM, `json` for whatever reads it next, `md` to send as a document.

    scout export --run 12 -o dossier.xlsx

## How it works

- **Plan, then branch.** One cheap call picks three or four areas worth researching, and
  each becomes its own short conversation with its own budget. One long conversation
  re-reads its history every turn, so ten times the depth costs forty times as much.
- **Registers first.** Legal identity and the people come from Companies House or the
  NHS organisation directory by direct lookup. The officer register names every director
  with the date they were appointed, whether or not the company ever built a team page,
  and links each one to the other companies they run. Search is billed per request
  rather than per token: on an early run ten searches were 82% of the bill.
- **Fetch, then escalate.** Plain HTTP first, reopened in Chromium only if the response
  is a bot challenge, an error, or too little text to read. The test is how much text
  came back, not what share of the document it was: a site can serve its whole homepage
  as HTML and still ship a megabyte of JavaScript beside it.
- **Record claims while the page is open**, with the URL and the quote. A model asked
  for its sources afterwards invents plausible ones.
- **Merge in plain Python.** No model runs in this step, so the corroboration count is a
  fact about the evidence rather than a judgement.

## Configuration

The model and the key are set in the dashboard. The rest live in `.env`, and
`uv run scout config` prints what is in effect.

| | |
|---|---|
| `ANTHROPIC_API_KEY` | Required. Also settable in the dashboard. |
| `SCOUT_MODEL` | `claude-haiku-5-5`. Also settable in the dashboard. Opus cost 34x more for identical measured work. |
| `SCOUT_DEPTH` | `shallow` (1 branch), `standard` (4), `deep` (6 plus follow-ups). Also set per run. |
| `SCOUT_ENGINE` | `browser`, `fetch`, or `browser_toolset`. |
| `SCOUT_TASK_BUDGET_TOKENS` | Per branch, not per run. Default 40,000. |
| `SCOUT_HEADED` | Show the browser window when one is needed. |
| `SCOUT_RESPECT_ROBOTS` | On by default. |
| `COMPANIES_HOUSE_API_KEY` | Free, and worth setting. Without it Scout reads the register's public pages instead of querying them, which works but costs steps. |

## Limits

Scout respects `robots.txt`. On a bot challenge or a 401, 403 or 429 it records the gap
and moves on. No CAPTCHA solving and no evasion.

Signing in is opt-in, per site, and done from the dashboard. Connect LinkedIn and Scout
uses that cookie to look up the profiles of people it has already found by name, at most
12 pages a run. It reads only those profiles.

For people it records what the company or a public register publishes, and nothing else:
the officer register, team and leadership pages, contact and imprint pages, press
contacts, filings. Work contact details are recorded where that page publishes them. It
never builds an email address from a pattern, never records a personal mobile, home
address or date of birth, and never takes anything from a contact database or
email-finding service. Those sell personal data the person did not publish, and a claim
whose real source cannot be cited is not evidence.
See [docs/data-protection.md](docs/data-protection.md).

Known weaknesses:

- Revenue is usually missing. It lives in filed accounts as PDF or iXBRL.
- One company at a time. No concurrency and no resume: at about thirty companies an
  hour, 500 of them is roughly seventeen hours, and a crash at 400 means re-running the
  rest by hand.
- Verification catches a fabricated quote, not a misread one. A real sentence attached
  to the wrong field passes.

## Development

```bash
uv sync --extra dev
uv run pytest           # 533 tests, no API key, no network
uv run pytest -m live   # a few that call free public APIs
```

The suite serves a fixture site whose content only appears after JavaScript runs, so the
browser path is tested rather than mocked. Suite and installers run on Ubuntu, macOS and
Windows on every push. Database changes go through Alembic.

## Licence

MIT. Changes are in [CHANGELOG.md](CHANGELOG.md).
