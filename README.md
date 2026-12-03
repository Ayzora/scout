# Scout

Give Scout a list of company domains. It researches each one and gives you back a row
per company, with the page and the sentence behind every claim.

Everything runs on your machine: the browser, the agent, the database. You bring an
Anthropic API key. A company costs about four cents and takes about two minutes, so Scout gets
through about thirty companies an hour, unattended.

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

## Install

```bash
git clone https://github.com/Ayzora/scout.git
cd scout
./scripts/install.sh        # Windows: .\scripts\install.ps1
```

The script installs [uv](https://docs.astral.sh/uv/) if you don't have it, fetches
Python 3.12, installs the packages and one Chromium, writes `.env` and creates the
database. Running it twice overwrites nothing.

Put your key in the `.env` it wrote:

```
ANTHROPIC_API_KEY=sk-ant-...
```

Then check the install:

```bash
uv run scout doctor
```

## Use it

```bash
uv run scout serve          # dashboard on http://127.0.0.1:8000
```

Or from the command line:

```bash
uv run scout research -d northgate.example \
  --objectives "who runs it, how big, what it sells, what changed recently" \
  --icp '{"sector": "UK manufacturing", "size": "50+ staff"}'

uv run scout research --csv leads.csv --objectives "..."   # needs a domain column
```

These don't call the API, so they cost nothing:

```bash
uv run scout verify --run 7              # recheck every quote against its page
uv run scout show --company-run 7        # the profile, with sources
uv run scout export --run 7 --out out.csv
uv run scout archive --run 7             # off the list, nothing removed; --restore undoes it
uv run scout delete --run 7              # irreversible, and it asks first
```

In the dashboard, archiving is how a run leaves the list, and the archive is the only
place one can be deleted. The money for a run has already been spent and the findings
are what it bought, so getting it off the screen is not the same decision as destroying
it.

`--objectives` or `--icp` is required. Without a goal the planner has no reason to
prefer one fact over another, and an early run came back with thirteen overlapping
service descriptions and nobody who worked there. `--icp` is a JSON description of who
you want, and each company is scored 0 to 100 against it. `--exploratory` skips the
check.

## What you get

Twenty-two fixed columns, the same for every company: `legal_name`, `trading_name`,
`website`, `registration_number`, `legal_status`, `regulator`, `headquarters_location`,
`country`, `contact_email`, `contact_phone`, `social_profiles`, `industry`,
`business_activities`, `products_services`, `employee_count`, `revenue`, `founded`,
`ownership`, `geographic_presence`, `target_markets`, `technology_signals`,
`recent_developments`.

Each exports with a second column naming the hosts it came from. A claim backed by two
independent sources, one of them a register or the company itself, is marked
corroborated. Anything that fits no column goes in `extras_json` rather than being
dropped. People are stored separately with their role, any profile the company links
for them, and the page that published them.

Every citation also records whether Scout actually opened that page. A claim taken from
a search result while the site itself refused the request is marked **not opened**,
wherever it appears — a register citation nobody could open is the most convincing row
a dossier can carry and the least supported.

Export from the dashboard or the command line, in four formats: `xlsx` to read and hand
on, `csv` for a CRM, `json` for whatever reads it next, `md` to send as a document.

    scout export --run 12 -o dossier.xlsx

## How it works

- **Plan, then branch.** One cheap call picks three or four areas worth researching, and
  each becomes its own short conversation with its own budget. One long conversation
  re-reads its history every turn, so ten times the depth costs forty times as much.
- **Registers first.** Legal identity comes from Companies House or the NHS organisation
  directory by direct lookup, and so do the people: the officer register names every
  director with the date they were appointed, whether or not the company ever built a
  team page, and links each one to the other companies they run. Search is billed per
  request rather than per token: on an early run ten searches were 82% of the bill.
- **Fetch, then escalate.** Plain HTTP first, reopened in Chromium only if the response
  is a bot challenge, an error, or too little text to read. How much text came back is
  the test, not what share of the document it was: a site can serve its whole homepage
  as HTML and still ship a megabyte of JavaScript beside it, and judging on the share
  alone opened a browser window to re-read pages the fetch already had.
- **Record claims while the page is open**, with the URL and the quote. A model asked
  for its sources afterwards invents plausible ones.
- **Merge in plain Python.** No model runs in this step, so the corroboration count is a
  fact about the evidence rather than a judgement.

## Configuration

All in `.env`. `uv run scout config` prints what is in effect.

| | |
|---|---|
| `ANTHROPIC_API_KEY` | Required. |
| `SCOUT_MODEL` | `claude-haiku-5-5`. Opus cost 34x more for identical measured work. |
| `SCOUT_DEPTH` | `shallow` (1 branch), `standard` (4), `deep` (6 plus follow-ups). |
| `SCOUT_ENGINE` | `browser`, `fetch`, or `browser_toolset`. |
| `SCOUT_TASK_BUDGET_TOKENS` | Per branch, not per run. Default 40,000. |
| `SCOUT_HEADED` | Show the browser window when one is needed. |
| `SCOUT_RESPECT_ROBOTS` | On by default. |
| `COMPANIES_HOUSE_API_KEY` | Free, and worth setting. Without it Scout reads the public register pages instead of querying them, which works but costs steps. |

## Limits

Scout respects `robots.txt`. On a bot challenge or a 401, 403 or 429 it records the gap
and moves on. No CAPTCHA solving, no evasion, no logging in, no LinkedIn.

For people it records what the company or a public register publishes, and nothing else:
the officer register, team and leadership pages, contact and imprint pages, press
contacts, filings. Work contact details are recorded where that page publishes them. It
never builds an email address from a pattern, never records a personal mobile, home
address or date of birth, and never takes anything from a contact database or
email-finding service — those sell personal data the person did not publish, and a claim
whose real source cannot be cited is not evidence.
See [docs/data-protection.md](docs/data-protection.md).

Known weaknesses:

- Corroboration is rare, 0 to 3% of claims so far. The agent finds a second source only
  when it happens to pass one.
- Revenue is usually missing. It lives in filed accounts as PDF or iXBRL.
- One company at a time. No concurrency and no resume: at about thirty companies an
  hour, 500 of them is roughly seventeen hours, and a crash at 400 means re-running the
  rest by hand.
- Verification catches a fabricated quote, not a misread one. A real sentence attached
  to the wrong field passes.

## Development

```bash
uv sync --extra dev
uv run pytest           # 332 tests, no API key, no network
uv run pytest -m live   # a few that call free public APIs
```

The suite serves a fixture site whose content only appears after JavaScript runs, so the
browser path is tested rather than mocked. Suite and installers run on Ubuntu, macOS and
Windows on every push. Database changes go through Alembic.

## Licence

MIT. Changes are in [CHANGELOG.md](CHANGELOG.md).
