"""Which statutory register covers a company, and how to reach it.

Scout started UK-only: one register, Companies House, hardcoded into the lookup. That
is the wrong shape for a tool whose whole claim is that it cites a source, because
every company outside the UK then has no register to cite and falls back to whatever
the web says about it.

This module is the table that fixes it. Each entry names a country's company register,
how to search it, and -- the part that matters for lead generation -- whether that
register publishes who the directors are. Registers differ enormously on that last
point: the UK and New Zealand publish full officer lists for free, Germany and
Singapore charge for the document that contains them, and the United States has no
federal company register at all.

Two kinds of access, kept apart on purpose:

- ``api``: Scout can query it directly and get structured data back. Free, exact, and
  no page to parse. Only Companies House (with a key) and SEC EDGAR qualify today.
- ``search_url``: Scout hands the agent the register's own search page to read. This
  works because a register's pages are server-rendered HTML that a plain fetch can
  read, and because the agent cites the page it read rather than a number this module
  guessed from a results list.

Nothing here scrapes a results page for a registration number. Getting that wrong
produces a confident, wrong legal identity, which is the single worst failure this
project can have.
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass

# The TLDs that say where a company is registered with enough confidence to act on.
# Deliberately excludes .com, .net, .org, .io, .ai and the rest of the generic space:
# a .com tells you nothing about jurisdiction, and guessing "US" from one would send
# every British company with a .com to the wrong register.
TLD_COUNTRY = {
    "uk": "GB",
    "ie": "IE",
    "de": "DE",
    "fr": "FR",
    "nl": "NL",
    "es": "ES",
    "it": "IT",
    "se": "SE",
    "no": "NO",
    "dk": "DK",
    "fi": "FI",
    "pl": "PL",
    "ca": "CA",
    "au": "AU",
    "nz": "NZ",
    "sg": "SG",
    "in": "IN",
    "za": "ZA",
    "ch": "CH",
    "at": "AT",
    "be": "BE",
    "pt": "PT",
    "jp": "JP",
    "hk": "HK",
}


@dataclass(frozen=True)
class Jurisdiction:
    """A country's company register, and what it will tell you."""

    code: str
    country: str
    register: str
    search_template: str
    #: Whether Scout queries this register directly rather than handing over a URL.
    api: bool = False
    #: Whether the register publishes director names without payment. The honest
    #: answer is no more often than you would expect, and a run that assumes yes
    #: produces an empty People panel with no explanation in it.
    officers_public: bool = True
    #: Whether a plain HTTP fetch of this register is refused. Several registers sit
    #: behind bot protection that answers 403 to anything without a browser, which
    #: Scout handles by escalating -- but the run page should say that is why a Chrome
    #: window opened, rather than leaving it to look like a fault.
    needs_browser: bool = False
    #: What a reader should know before trusting or chasing this register.
    note: str = ""

    def search_url(self, name: str) -> str:
        return self.search_template.format(q=urllib.parse.quote(name))


# Ordered roughly by how often a UK- or US-facing consultancy meets them. The table is
# the whole feature: adding a country is a row here, not a branch in the lookup.
JURISDICTIONS: dict[str, Jurisdiction] = {
    "GB": Jurisdiction(
        code="GB",
        country="United Kingdom",
        register="Companies House",
        search_template=(
            "https://find-and-update.company-information.service.gov.uk"
            "/search/companies?q={q}"
        ),
        api=True,
        note=(
            "Free API with a key, and the officer register is public: every director, "
            "their appointment date, and their other directorships."
        ),
    ),
    "FR": Jurisdiction(
        code="FR",
        country="France",
        register="Annuaire des Entreprises",
        search_template="https://annuaire-entreprises.data.gouv.fr/rechercher?terme={q}",
        api=True,
        note=(
            "The French government publishes a free, keyless API over the national "
            "register, and it names the dirigeants -- the directors -- with their "
            "role. After Companies House it is the most useful register here."
        ),
    ),
    "US": Jurisdiction(
        code="US",
        country="United States",
        register="SEC EDGAR, and the state's Secretary of State",
        search_template="https://www.sec.gov/cgi-bin/browse-edgar?company={q}&action=getcompany",
        api=True,
        # False because it is false for most US companies: EDGAR names the directors
        # and officers of a company that *files*, and the great majority do not. A
        # reader told "free" would expect it to work for the private company in front
        # of them, and it will not.
        officers_public=False,
        needs_browser=True,
        note=(
            "There is no federal company register. EDGAR covers companies that file "
            "with the SEC -- public companies and large funds -- and for those the "
            "proxy statement names the board. A private US company is registered with "
            "one state, usually Delaware, whose register publishes the registered "
            "agent rather than the directors. Expect officers to come from the "
            "company's own site, not from a register.\n"
            "For a company that does file, Scout reads EDGAR directly and gets the "
            "legal name, the state of incorporation, the business address, a "
            "switchboard number and every insider who has filed -- which is the "
            "directors and officers, by name. www.sec.gov refuses a plain fetch "
            "unless the caller puts a contact address in the User-Agent, so the two "
            "hosts that do not ask for one are used instead of inventing one."
        ),
    ),
    "IE": Jurisdiction(
        code="IE",
        country="Ireland",
        register="Companies Registration Office",
        search_template="https://core.cro.ie/search?s={q}",
        note="Company search is free; officer details are behind a paid document.",
        officers_public=False,
        needs_browser=True,
    ),
    "DE": Jurisdiction(
        code="DE",
        country="Germany",
        register="Handelsregister",
        search_template="https://www.unternehmensregister.de/ureg/",
        officers_public=False,
        needs_browser=True,
        note=(
            "Free to search since 2022, but it is a JavaScript form, so expect a "
            "browser. handelsregister.de itself would not answer at all from here. "
            "Managing directors are in the registered extract rather than at a plain "
            "URL -- and the Impressum on the company's own site is legally required "
            "to name them, which is usually the faster route."
        ),
    ),
    "NL": Jurisdiction(
        code="NL",
        country="Netherlands",
        register="KVK Handelsregister",
        search_template="https://www.kvk.nl/zoeken/?handelsnaam={q}",
        officers_public=False,
        note="Free to search. Officer details require a paid extract.",
    ),
    "CA": Jurisdiction(
        code="CA",
        country="Canada",
        register="Corporations Canada, and the province's register",
        search_template=(
            "https://ised-isde.canada.ca/cc/lsrch/srch?wbdisable=true&q={q}"
        ),
        note=(
            "Federal incorporation publishes directors for free. A provincially "
            "incorporated company is in its province's register instead, and those "
            "vary -- Ontario and Quebec charge, British Columbia does not."
        ),
    ),
    "AU": Jurisdiction(
        code="AU",
        country="Australia",
        register="ASIC Connect",
        search_template="https://connectonline.asic.gov.au/RegistrySearch/faces/landing/SearchRegisters.jspx",
        officers_public=False,
        note=(
            "Company name and status are free; officeholders require a paid extract. "
            "ABN Lookup is free and gives the trading names and the registered entity."
        ),
    ),
    "NZ": Jurisdiction(
        code="NZ",
        country="New Zealand",
        register="New Zealand Companies Office",
        search_template="https://app.companiesoffice.govt.nz/companies/app/ui/pages/companies/search?q={q}",
        note=(
            "One of the most open registers anywhere: directors, their addresses as "
            "filed, shareholdings and the full filing history, all free."
        ),
    ),
    "SG": Jurisdiction(
        code="SG",
        country="Singapore",
        register="ACRA BizFile",
        search_template="https://www.bizfile.gov.sg/ngbbizfileinternet/faces/oracle/webcenter/portalapp/pages/BizfileHomepage.jspx",
        officers_public=False,
        note="Free name search only. Everything else, officers included, is a paid profile.",
    ),
    "IN": Jurisdiction(
        code="IN",
        country="India",
        register="Ministry of Corporate Affairs",
        search_template="https://www.mca.gov.in/mcafoportal/viewCompanyMasterData.do",
        needs_browser=True,
        note=(
            "Master data including the directors' identification numbers is free. "
            "The site is slow and session-based, so expect a browser."
        ),
    ),
    "ZA": Jurisdiction(
        code="ZA",
        country="South Africa",
        register="CIPC",
        search_template="https://www.bizportal.gov.za/",
        officers_public=False,
        note="Requires an account for most detail; the free portal gives name and status.",
    ),
}

#: What to do when the country is not in the table, or not known.
UNKNOWN_NOTE = (
    "No statutory register is configured for this country, so legal identity has to "
    "come from the company's own filings and pages, and should be recorded as such "
    "rather than as a register fact."
)


def normalise(country: str | None) -> str | None:
    """Turn whatever was typed into a country code this table knows.

    Accepts a code (``gb``), a country name (``United Kingdom``), and the handful of
    names people actually use for the United Kingdom and the United States.
    """
    if not country:
        return None
    raw = country.strip().lower()
    if not raw or raw in {"auto", "any", "unknown"}:
        return None
    aliases = {
        "uk": "GB",
        "u.k.": "GB",
        "britain": "GB",
        "great britain": "GB",
        "england": "GB",
        "scotland": "GB",
        "wales": "GB",
        "usa": "US",
        "u.s.": "US",
        "u.s.a.": "US",
        "america": "US",
        "holland": "NL",
        "eire": "IE",
    }
    if raw in aliases:
        return aliases[raw]
    upper = raw.upper()
    if upper in JURISDICTIONS:
        return upper
    for code, j in JURISDICTIONS.items():
        if raw == j.country.lower():
            return code
    return None


def from_domain(domain: str | None) -> str | None:
    """The country a domain implies, or None when it implies nothing.

    A ``.com`` implies nothing. Returning "US" for one would be the same UK-centrism
    this module exists to remove, pointed at a different country.
    """
    if not domain:
        return None
    host = domain.strip().lower().split("/")[0]
    parts = [p for p in host.split(".") if p]
    if len(parts) < 2:
        return None
    return TLD_COUNTRY.get(parts[-1])


def resolve(country: str | None, domain: str | None = None) -> Jurisdiction | None:
    """The register to use: what was asked for, else what the domain implies."""
    code = normalise(country) or from_domain(domain)
    return JURISDICTIONS.get(code) if code else None


def describe(country: str | None, domain: str | None = None) -> str:
    """One paragraph for the research prompt, naming the register and its limits."""
    j = resolve(country, domain)
    if j is None:
        return UNKNOWN_NOTE
    officers = (
        "It publishes the directors for free."
        if j.officers_public
        else "It does not publish the directors for free, so names have to come from "
        "the company's own pages or its filings."
    )
    return f"{j.country}: {j.register}. {officers} {j.note}".strip()


def choices() -> list[dict]:
    """The table as the interface needs it, with the open registers marked."""
    return [
        {
            "code": j.code,
            "country": j.country,
            "register": j.register,
            "officers_public": j.officers_public,
            "api": j.api,
        }
        for j in sorted(JURISDICTIONS.values(), key=lambda j: j.country)
    ]
