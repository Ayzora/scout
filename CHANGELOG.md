# Changelog

Notable changes, newest first. Versions follow [semantic versioning](https://semver.org).

## Unreleased

- Corroborated is no longer a headline figure, and core coverage says what it counts.
  Corroboration measures how many facts are published in two places, which for a small
  private company is almost none: a product range is published by the company and
  nobody else, a register of directors by the register and nobody else, and neither
  can ever be confirmed twice. One real run read 2 of 46 while all 44 others had a
  page behind them, and the number was taken as a score out of everything. It still
  marks the rows it applies to, and it is still what finds the conflicts. Beside core
  coverage there is now an "i" that says it means nine named columns and is not a
  score, because the label alone did not.

- Corroboration counts facts two sources actually confirmed. It was reading zero on
  runs where the register and the company's own site each stood behind three separate
  fields. Agents write the answer and then why, in one string, so "1945 (incorporated
  7 June 1945 per Companies House)" and "1945 (site says manufacturing since 1945;
  80th anniversary 2025)" are one date written twice. Comparison held them apart,
  because the test for a real disagreement is that the numbers differ and each aside
  brought numbers of its own. Values are now compared a second time with the aside
  stripped, and only when stripping removed something, so two bare values that
  disagree are not given another chance to agree.
- A value that restates another more precisely now merges with it, on fields that can
  hold only one answer. "1945" and "7 June 1945" are one founding date seen from two
  sources. That was already understood well enough not to report it as a conflict, but
  the two stayed separate, so each kept one source and neither corroborated. The fuller
  statement is kept. List fields are left alone: inside "compression and tension
  springs" sits a narrower product, not the same one said twice.

- `website` is filled in from the domain the run was given, instead of being left to
  an agent that could never establish it. Every finding must carry a quote from the
  page behind it, and no page says "our website is example.com", so an agent obeying
  that rule had nothing to write and the column came back empty while the answer sat
  in the run's own input. Scout now fills it and says so, with the first page it
  actually opened on that host as the evidence and no quote invented to go with it.
  Nothing is recorded when no page on the domain was ever opened, because then the
  site is precisely what has not been established, and an answer from an agent still
  wins, because a redirect to the real site beats the domain that was typed.
- A signed-in people branch is given more room. The connected account was reaching
  the brief and being skipped anyway, and the branch said why in its own summary:
  "LinkedIn was not opened this run (budget exhausted)". It meant to go. It had spent
  its budget on the register and the contact page first, because it paces itself
  against the figure it is handed and a signed-in site is a stop the other branches
  do not have. With room for that stop, the same company came back with a managing
  director and a profile to reach him through, where four runs before it had returned
  five directors from the register and no route to any of them.
- The instruction to visit a connected site is no longer conditional. "When you have a
  name with no way to reach it" was read as already satisfied the moment a switchboard
  and a shared inbox turned up, although neither reaches any named director.

- The footer links to the source, and carries a Reset that clears the counters in the
  masthead. Those counters are real row counts, so there is nothing to zero on its
  own: a reset deletes the runs, and the footer says so and asks before it does.
  Unlike deleting from the archive it takes unarchived runs too, because selecting
  every run by hand is the chore it exists to remove, and it takes the companies with
  it, which a per-run delete deliberately leaves behind for later runs to point at. A
  run still going is refused, as everywhere else.
- Less text on the New run page. The lede is two sentences, the browser note is one
  line, and the ideal customer field shows its format with the example button instead
  of explaining brackets and commas in a paragraph. The sign-in paragraph is gone: the
  LinkedIn row itself now says what connecting is for and that Scout only uses the
  sign-in cookie and cannot see your own profile, which is the only part anyone was
  reading it for. What to collect is a text area, because people were writing
  sentences into a one-line box.

## 0.4.0 - 2026-12-04

Sites Scout can be signed in to, and a quieter interface.

### Connected accounts

- Scout can be signed in to a site and read it as the operator. The New run page has a
  row per connectable site with a Connect button: it opens a browser window on the
  operator's own machine, they sign in by hand, and Scout keeps the resulting cookie.
  The password is typed into the real site in a window they can see. Scout never sees
  it and never stores it. `scout connect`, `scout connections` and `scout disconnect`
  do the same from the terminal.
- LinkedIn is the first connector, because it is where the people at a small company
  are named. A register names directors and nobody else; a company website names
  whoever it chooses. Everyone in between was a blank that no amount of searching
  filled: ten company-runs produced sixteen named people and one contact route.
- A session lasts thirty days, enforced on every read rather than displayed. Past the
  date the cookie is not used, the robots exemption lapses, and the agent is no longer
  told it has an account. The file is written through a temporary name and left
  readable only by its owner, and the cookie is never sent to the browser.
- A site whose `robots.txt` refuses every automated reader is read anyway, for a
  connected host only. LinkedIn answers `Disallow: /` to everyone, so without this a
  signed-in account still reads nothing. A site nobody has connected stays refused.
- What a session licences is capped and written down: twelve pages per run, pages
  about this company or its named people, no exports, no connection lists, no paging
  through results, and nothing the operator's account can see that the public cannot.
- The instruction to go and look lives in the people branch's brief, not only in the
  system prompt. Permission alone changed nothing: a signed-in run read the company's
  own site and the register, exactly as the signed-out run had, and never opened
  LinkedIn once. The brief is an ordered list of places to look, and a site that is
  not on the list is not visited however allowed it is. With the step on the list, the
  same company came back with a director's job title and a profile to reach her
  through, where the register had given a name and nothing else.
- `scout verify` re-reads signed out, on purpose. A page that needed a sign-in is
  reported unreachable there, which is the true answer: a reader of the dossier cannot
  open it either.

### The interface says less

- The New run page explains itself without naming a protocol. "Scout reads each page
  over plain HTTP first" is now "Most pages Scout can read straight away", and the
  rest of that note lost its engineering.
- The trace lines report what happened instead of justifying it. "Read example.com
  directly, without a browser" is now "Read example.com"; "Could not establish revenue,
  and said so rather than guessing" is "No revenue found". The explanatory paragraphs
  on the archive, verification and evidence panels were cut to a sentence each.
- En and em dashes are gone from everything a person sees. Empty cells show a plain
  hyphen. Two dashes remain in code that operates on them: the character map in
  `verify.py` and the value-splitting pattern in `app.js`.

### People

- When a person is named with no way to reach them, the agent is told to search for
  their profile, and to record it only where the result ties that name to this
  company. A profile belonging to someone of the same name at another company is a
  wrong answer rather than a partial one.

## 0.3.0 — 2026-12-02

Contact information as the output, a browser that stays shut unless it is needed, and a
dashboard that says what it is doing.

### Registers, in more than one country

- Scout was UK-only, with Companies House hardcoded into the lookup. A new jurisdiction
  table covers twelve countries, naming each register, how to search it, and — the part
  that decides whether a run finds anyone — whether that register publishes directors
  for free. Several do not, and a run that assumes they do produces an empty People
  panel with nothing to explain it.
- Three registers are now queried directly instead of handed over as a link: Companies
  House, the French `Annuaire des Entreprises` (keyless, and it names the dirigeants),
  and SEC EDGAR.
- `--country`, a matching control on the form, and `scout registers` to list the table.
  Left unset the country comes from the domain: a `.co.uk` goes to Companies House, a
  `.fr` to the French register. A `.com` is treated as saying nothing, because reading
  "United States" out of one is the same mistake pointed at a different country.
- French officer data drops the birth dates the register publishes, as the UK path
  already did, and honours `opposition_diffusion_commerciale` — the flag a French
  company sets to refuse commercial use of its register entry.

### People, and how to reach them

- The people branch gets ten searches and twelve fetches, not two and six. Measured:
  a run against a company whose directors publish nothing on its own site opened eight
  pages, seven of them on that site, made no web search at all, and reported no contact
  route for anybody. The branch whose entire job is finding what is *not* on the home
  page was the one given the smallest allowance, because the rule that trims searches
  once the company has been located treated "we know where the company lives" as "we
  know where its people are".
- The Scope section was pulling the other way and winning: "a good run is a handful of
  pages" is a stronger instruction than "widen the search". Contact routes are now an
  explicit exception to it, and only while none has been found.
- Added the sources that actually carry a work address next to a name — research
  papers, patent filings, grant records, press releases, regulatory filings,
  professional registers — rather than only the ones that list a company.

- A `contacts` field set, and the dashboard now asks for it by default. `core` has no
  `contact_email` or `contact_phone` in it and the web form sent no field list at all,
  so every run started from the dashboard quietly skipped the two fields a lead list
  exists for — a run could find exactly the right company and no way to reach it.
  `--fields contacts` does the same from the command line.
- `lookup_officers` reads the statutory officer register: every director with the date
  they were appointed, free, whether or not the company ever built a team page. The
  previous runs recorded 67 people and not one contact detail between them.
- `lookup_appointments` lists the other companies an officer runs, which is the thing a
  team page cannot tell you.
- The agent is now told where published work contact details actually live — contact and
  imprint pages, press contacts, filings, trade directories and listings — and to record
  a weakly-sourced one rather than leave a blank. It is still forbidden to assemble an
  address from a pattern, to record a personal mobile, home address or date of birth, or
  to take anything from a contact database or email-finding service.
- The People tab leads with how to reach the business, then lists people with a
  published route first. Anything resting on neither the company nor a register carries
  an amber `unverified` flag, so a directory-sourced number is usable without being
  mistaken for a filing.

### The browser

- A page is only reopened in Chromium when the fetch came back with too little text to
  read. Judged on the text-to-HTML *share*, as before, a site that served its whole
  homepage as HTML but shipped a megabyte of JavaScript beside it opened a browser
  window to re-read text the fetch already had. Measured against real sites, one such
  page already held 94% of the rendered text and another held more than the render did.

### The dashboard

- Fixed a navigation item that would not highlight. An unmatched route drew "No such
  page" without clearing the current marker, so the previous page's item stayed lit —
  which is exactly what a browser running a cached older `app.js` looks like once
  `index.html` gains a route that script has never heard of. The nav now clears, and
  asset URLs carry the version so a stale script cannot outlive its page in the first
  place.
- A run says what it is doing, in a sentence, while it does it — and names the Chrome
  window as its own when one opens, which it previously left unexplained on the
  operator's screen. The trace reads as sentences rather than tool names, with the
  measurement kept underneath.
- Runs can be archived, restored, and deleted from the archive: select them in the list
  and the actions appear. Deleting is refused anywhere else, because the money for a run
  has been spent and the findings are what it bought, so clearing one off the list is not
  the same decision as destroying it. It asks to confirm in the bar you clicked rather
  than in a browser dialog, and an armed delete does not survive leaving the page.
  `scout archive` and `scout delete` do the same from the command line.
- The ideal-customer field explains the format in plain words and will fill in a working
  example, instead of asking for valid JSON and leaving you to it.
- Padding, row heights and the run list: a long objectives sentence used to wrap to six
  lines in a narrow window and drag every figure beside it down a 150px cell.
- Tables lay out properly. `width: 100%` shares surplus width among every column in
  proportion, so a column holding "3" was handed 145px and the status ended up 189px
  from the cost it belongs beside — a row of figures scattered across the screen.
  Short columns now shrink to their contents and the text column takes the surplus.
  Every value sits under the left edge of its own heading, except the status, which is
  centred because its values are words of different lengths rather than figures. Short
  cells sit on the row's optical centre instead of its first line, which previously
  left a quarter of each row empty beneath them.
- An edited stylesheet reaches the browser. Asset URLs were stamped with the release
  version, which changes a few times a year while those files change many times a day:
  the URL never moved, so the browser answered it from its own cache and a restarted
  server changed nothing on screen. The stamp is a hash of the file's contents now, the
  page is sent `no-store` and the assets `no-cache`.
- Source links open the page the claim came from. A profile cell carries hosts, because
  hosts are what corroboration is counted on, and those went straight into an `href`:
  clicking `example.com` asked the dashboard for `/example.com` and got its own 404.
  Claims carry their pages through to the surface now.
- The new-run form no longer offers a Start button before the server has said whether
  there is a key to spend. It read an attribute the masthead sets once `/api/health`
  answers, so opening the form directly left it live on a server that could not run
  anything.

### Downloading a run

- Every export is on the run page: Excel, CSV, JSON and Markdown, each saying what it
  is for. The Excel file is six sheets — companies, profile, people, evidence, what was
  not found, and what the run cost — with frozen headings, filters and live links.
- Downloads are built in memory and sent with the run's name on them. They were written
  to a temporary directory and deleted once the response was sent, so a browser that
  asks twice — which Chrome does — got the second answer after the delete; and with no
  `Content-Disposition`, every file arrived named after the URL that fetched it, so four
  different exports all landed as `export.json`.

### The model and the key

- Both can be set from the dashboard, behind the line in the masthead that already
  names them. They were environment variables and nothing else, which is right for one
  person at a terminal and useless for anyone being handed the tool.
- The model picker shows each model's published price and says what a dearer one costs
  in multiples of the cheapest — a figure derived from the price table rather than
  written down, so it stays true when prices change. Scout's own cost figures were
  measured on the cheapest model, and it says so.
- The key is written to the same `.env` the command line reads, the file is made
  readable only by its owner, and it is never sent back to the browser: the dashboard
  shows the last four characters, enough to tell which key is in use and not enough to
  spend it. Neither can be changed while a run is in progress, which would bill one run
  at two rates and report it at one.

### Figures

- Costs are shown in dollars everywhere a person reads them, to the same number of
  decimals, through one formatter — the dashboard, the masthead total, the branch tree
  and the command line. Previously the dashboard mixed four-decimal and three-decimal
  dollars and the case study quoted cents below a dollar and dollars above it, which
  asks a reader to convert before they can compare two runs. Dollars is also what the
  API bills in and what the database stores, so nothing is converted on the way out.
- Exactly zero reads as `$0.00` rather than `$0.0000`: a run that has spent nothing is
  not a very small measurement.
- The quoted price is four cents and two minutes per company — about thirty companies
  an hour, unattended — and agrees with the measured database and the case study. The README said
  4p, the case study said 2.9p, and neither matched "500 companies for twelve pounds".
  Settled on dollars throughout, which is what the API bills in and what the database
  stores, so no figure on the page is a conversion of another one.
- "Claims recorded" and "carry a quote" are now counted against the same denominator.

## 0.2.0 — 2026-11-25

Windows support, and proof for the other two.

- `scripts/install.ps1` installs Scout on Windows. The bash installer could not: uv's
  shell script does not run there.
- The suite runs on Ubuntu, macOS and Windows on every push, and each installer runs on
  a clean machine. Before this, only Linux was tested and the rest was assumption.
- Line endings are pinned so a Windows clone does not rewrite `install.sh` to CRLF,
  which stops it running under WSL or Git Bash.
- Tests no longer read files at the platform's default encoding, which on Windows is
  cp1252 and fails on any file holding a dash or a diamond. The source already had this
  right; a test now keeps it that way.

Not covered: watching the browser work (`SCOUT_HEADED=true`) on Windows, because the
CI runners have no desktop session.

## 0.1.1 — 2026-11-25

The dashboard tests assumed an API key was configured, so they passed on a developer's
machine and timed out in CI, where the Start button is correctly disabled. The suite no
longer behaves differently depending on whose shell it ran in. No change to the tool
itself.

## 0.1.0 — 2026-11-25

First release. Scout turns a list of company domains into one row per company,
with the page and the sentence behind every claim.

### Research

- Plans each company into three or four short branch conversations rather than one
  long one, so depth costs linearly instead of quadratically.
- Queries statutory registers directly for legal identity, which is free and exact
  where a web search is billed per request.
- Reads pages over plain HTTP and escalates to a real browser only when the response
  is a bot challenge, an error, or a shell that renders client-side.
- Refuses to run without a goal: research with no objectives or ideal customer has
  no reason to prefer one fact over another.
- Scores each company against an ideal customer profile, with the criteria it matched
  and missed.

### Output

- Twenty-one fixed columns, the same for every company, each exported alongside the
  hosts it came from. Findings matching no column are kept rather than dropped.
- A claim backed by two independent sources, one of them a register or the company
  itself, is marked corroborated.
- People are recorded only where the company or a public register publishes them.

### Verification

- `scout verify` reopens every cited page and checks the stored quote is on it. No
  model is involved, so it is free and repeatable.
- Handles Markdown, rendered text and scripts written without spaces between words.

### Interface

- A local dashboard at `scout serve`: runs, live progress, the profile with sources,
  people, every claim with its quote, and the agent's trace.
- Plain HTML, CSS and JavaScript, so installing Scout needs no Node toolchain.

### Install

- `scripts/install.sh` installs uv, Python 3.12, the packages and one Chromium, and
  is safe to run twice.
- `scout doctor` reports what is missing and what to type.

### Known limits

- One company at a time: no concurrency and no resume.
- Corroboration is rare in practice — most claims rest on a single source, and this
  is reported rather than hidden.
- Revenue is usually missing; it lives in filed accounts rather than on a page.
- Verification catches a fabricated quote, not a real quote attached to the wrong
  field.
