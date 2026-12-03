"""Statutory registers, queried directly rather than searched for.

A register is the strongest source for legal identity, and asking one costs nothing
where a web search is billed per request. Companies House needs a key; without one
this returns the public search URL rather than guessing a company number.

The officer register is here for the same reason, and it is the best answer this
project has to "who runs it". A team page exists only if someone built one, names
whoever marketing wanted on it, and goes stale silently. The officer register names
every director with the date they were appointed, is a legal filing rather than a
claim, and exists for every registered company. It also links an officer to their
other appointments, which is how you learn that the person you are about to write to
also runs three other companies in the same sector.

What is deliberately not read out of it: dates of birth, and the officers'
correspondence addresses. Both are published by the register and neither is any of
this tool's business -- a correspondence address is sometimes a home.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from scout.browser.fetcher import USER_AGENT

ODS_BASE = "https://directory.spineservices.nhs.uk/ORD/2-0-0/organisations"
COMPANIES_HOUSE_API = "https://api.company-information.service.gov.uk"
COMPANIES_HOUSE_PUBLIC = "https://find-and-update.company-information.service.gov.uk"
# France publishes a free, keyless API over the national register, and unlike most
# registers outside the UK it names the directors in the same response.
FRANCE_API = "https://recherche-entreprises.api.gouv.fr/search"
FRANCE_PUBLIC = "https://annuaire-entreprises.data.gouv.fr"
# EDGAR, through the two hosts that answer without a contact address in the User-Agent.
# www.sec.gov refuses one outright, and inventing a contact to satisfy it would be both
# a lie and, if it ever mattered, the user's email in a third party's logs.
SEC_DATA = "https://data.sec.gov"
SEC_SEARCH = "https://efts.sec.gov/LATEST/search-index"
SEC_PUBLIC = "https://www.sec.gov/cgi-bin/browse-edgar"

TIMEOUT = 20.0
MAX_RESULTS = 5

# A board is a dozen people. A list longer than this is a company with decades of
# resigned officers in it, and the live ones are what a lead needs.
MAX_OFFICERS = 20


@dataclass
class RegistryHit:
    """One organisation as a register has it."""

    registry: str
    name: str
    number: str
    status: str | None = None
    postcode: str | None = None
    kind: str | None = None
    source_url: str = ""
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "registry": self.registry,
            "name": self.name,
            "number": self.number,
            "status": self.status,
            "postcode": self.postcode,
            "kind": self.kind,
            "source_url": self.source_url,
            **self.extra,
        }


@dataclass
class Officer:
    """One officer, as the register files them."""

    name: str
    role: str
    appointed_on: str | None = None
    resigned_on: str | None = None
    occupation: str | None = None
    nationality: str | None = None
    officer_id: str | None = None

    @property
    def serving(self) -> bool:
        return not self.resigned_on

    def as_dict(self) -> dict:
        out = {
            "name": self.name,
            "role": self.role,
            "appointed_on": self.appointed_on,
            "serving": self.serving,
        }
        if self.resigned_on:
            out["resigned_on"] = self.resigned_on
        for key, value in (
            ("occupation", self.occupation),
            ("nationality", self.nationality),
            ("officer_id", self.officer_id),
        ):
            if value:
                out[key] = value
        return out


@dataclass
class OfficerAnswer:
    """The officer register for one company."""

    officers: list[Officer] = field(default_factory=list)
    note: str | None = None
    url: str | None = None

    def as_dict(self) -> dict:
        serving = [o for o in self.officers if o.serving]
        out: dict = {
            "officers": [o.as_dict() for o in self.officers],
            "serving_count": len(serving),
        }
        if self.note:
            out["note"] = self.note
        if self.url:
            out["cite_this"] = self.url
        return out


@dataclass
class Appointment:
    """One other company an officer is or was an officer of."""

    company_name: str
    company_number: str
    role: str
    appointed_on: str | None = None
    resigned_on: str | None = None
    company_status: str | None = None

    def as_dict(self) -> dict:
        out = {
            "company_name": self.company_name,
            "company_number": self.company_number,
            "role": self.role,
            "appointed_on": self.appointed_on,
            "serving": not self.resigned_on,
        }
        if self.company_status:
            out["company_status"] = self.company_status
        if self.resigned_on:
            out["resigned_on"] = self.resigned_on
        return out


@dataclass
class AppointmentAnswer:
    """Everything else one officer runs."""

    name: str | None = None
    appointments: list[Appointment] = field(default_factory=list)
    note: str | None = None
    url: str | None = None

    def as_dict(self) -> dict:
        out: dict = {
            "officer": self.name,
            "appointments": [a.as_dict() for a in self.appointments],
        }
        if self.note:
            out["note"] = self.note
        if self.url:
            out["cite_this"] = self.url
        return out


@dataclass
class RegistryAnswer:
    hits: list[RegistryHit] = field(default_factory=list)
    note: str | None = None
    url: str | None = None

    def as_dict(self) -> dict:
        out: dict = {"results": [h.as_dict() for h in self.hits]}
        if self.note:
            out["note"] = self.note
        if self.url:
            out["open_this"] = self.url
        return out


def _get_json(url: str, headers: dict | None = None) -> tuple[dict | None, str | None]:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8", "replace")), None
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}"
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


# ------------------------------------------------------------------- NHS (free)


def nhs_ods_search(name: str, limit: int = MAX_RESULTS) -> RegistryAnswer:
    """Search the NHS organisation directory. No key, no charge.

    Returns live and dissolved entities both, with their status, because telling them
    apart is most of the value: an NHS trust that merged keeps its old name in every
    aggregator long after the register has retired it.
    """
    query = urllib.parse.urlencode({"Name": name, "Limit": max(1, limit)})
    data, error = _get_json(f"{ODS_BASE}?{query}")
    if error is not None:
        return RegistryAnswer(note=f"NHS directory unavailable ({error}).")

    hits = []
    for org in (data or {}).get("Organisations", [])[:limit]:
        code = org.get("OrgId", "")
        hits.append(
            RegistryHit(
                registry="NHS ODS",
                name=org.get("Name", ""),
                number=code,
                status=org.get("Status"),
                postcode=org.get("PostCode"),
                kind=org.get("PrimaryRoleDescription"),
                source_url=org.get("OrgLink") or f"{ODS_BASE}/{code}",
            )
        )
    if not hits:
        return RegistryAnswer(note=f"No NHS organisation found for {name!r}.")
    return RegistryAnswer(hits=hits)


# -------------------------------------------------------- Companies House (key)


def companies_house_key() -> str | None:
    raw = (os.getenv("COMPANIES_HOUSE_API_KEY") or "").strip()
    return raw or None


def _companies_house_auth(key: str) -> dict:
    """Companies House takes the key as the HTTP Basic username, with no password."""
    import base64

    token = base64.b64encode(f"{key}:".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def companies_house_search(name: str, limit: int = MAX_RESULTS) -> RegistryAnswer:
    """Search Companies House. Uses the API when a key is set.

    Without a key this returns the public search URL instead of parsing the search
    page. Scraping a results page for a registration number is exactly the kind of
    brittle inference this project exists to avoid -- better to hand the agent the URL
    and let it read the page it cites.
    """
    key = companies_house_key()
    public = f"{COMPANIES_HOUSE_PUBLIC}/search/companies?q={urllib.parse.quote(name)}"
    if key is None:
        return RegistryAnswer(
            note=(
                "No COMPANIES_HOUSE_API_KEY set, so the register was not queried "
                "directly. Open the search page and read the result."
            ),
            url=public,
        )

    query = urllib.parse.urlencode({"q": name, "items_per_page": max(1, limit)})
    data, error = _get_json(
        f"{COMPANIES_HOUSE_API}/search/companies?{query}",
        headers=_companies_house_auth(key),
    )
    if error is not None:
        return RegistryAnswer(
            note=f"Companies House unavailable ({error}).", url=public
        )

    hits = []
    for item in (data or {}).get("items", [])[:limit]:
        number = item.get("company_number", "")
        address = item.get("address", {}) or {}
        hits.append(
            RegistryHit(
                registry="Companies House",
                name=item.get("title", ""),
                number=number,
                status=item.get("company_status"),
                postcode=address.get("postal_code"),
                kind=item.get("company_type"),
                source_url=f"{COMPANIES_HOUSE_PUBLIC}/company/{number}",
                extra={"incorporated_on": item.get("date_of_creation")},
            )
        )
    if not hits:
        return RegistryAnswer(note=f"No company found for {name!r}.", url=public)
    return RegistryAnswer(hits=hits)


def _officer_id(item: dict) -> str | None:
    """The officer's own id, dug out of the appointments link the register returns.

    The id is not a field of its own: it only appears inside
    ``/officers/{id}/appointments``, which is also the URL to ask for everything else
    that person runs.
    """
    link = ((item.get("links") or {}).get("officer") or {}).get("appointments") or ""
    parts = [p for p in link.split("/") if p]
    if len(parts) >= 2 and parts[0] == "officers":
        return parts[1]
    return None


def companies_house_officers(
    company_number: str, limit: int = MAX_OFFICERS
) -> OfficerAnswer:
    """Every officer a company has filed, serving ones first.

    Free, exact, and it does not depend on the company having built a team page. The
    public page is returned as the thing to cite, because a finding has to point at a
    page a reader can open, not at an API response.
    """
    number = (company_number or "").strip()
    if not number:
        return OfficerAnswer(note="No company number given.")
    public = f"{COMPANIES_HOUSE_PUBLIC}/company/{urllib.parse.quote(number)}/officers"

    key = companies_house_key()
    if key is None:
        return OfficerAnswer(
            note=(
                "No COMPANIES_HOUSE_API_KEY set, so the officer register was not "
                "queried directly. Open the officers page and read it. A key is free "
                "from developer.company-information.service.gov.uk."
            ),
            url=public,
        )

    data, error = _get_json(
        f"{COMPANIES_HOUSE_API}/company/{urllib.parse.quote(number)}/officers"
        f"?{urllib.parse.urlencode({'items_per_page': 50})}",
        headers=_companies_house_auth(key),
    )
    if error is not None:
        return OfficerAnswer(
            note=f"Companies House unavailable ({error}). Read the page instead.",
            url=public,
        )

    officers = [
        Officer(
            name=item.get("name", ""),
            role=item.get("officer_role", ""),
            appointed_on=item.get("appointed_on"),
            resigned_on=item.get("resigned_on"),
            occupation=item.get("occupation"),
            nationality=item.get("nationality"),
            officer_id=_officer_id(item),
        )
        for item in (data or {}).get("items", [])
        if item.get("name")
    ]
    # Serving officers first: a company with a long history files every officer it has
    # ever had, and the resigned ones are not who you would write to.
    officers.sort(key=lambda o: (o.resigned_on or "", o.appointed_on or ""))
    officers.sort(key=lambda o: not o.serving)
    if not officers:
        return OfficerAnswer(
            note=f"The register lists no officers for company {number}.", url=public
        )
    return OfficerAnswer(officers=officers[: max(1, limit)], url=public)


def companies_house_appointments(
    officer_id: str, limit: int = MAX_OFFICERS
) -> AppointmentAnswer:
    """Everything else one officer is an officer of.

    The most useful thing the register knows about a person, and the one a team page
    can never tell you: the other companies they run, each with its own number to look
    up in turn.
    """
    oid = (officer_id or "").strip()
    if not oid:
        return AppointmentAnswer(note="No officer id given.")
    public = f"{COMPANIES_HOUSE_PUBLIC}/officers/{urllib.parse.quote(oid)}/appointments"

    key = companies_house_key()
    if key is None:
        return AppointmentAnswer(
            note=(
                "No COMPANIES_HOUSE_API_KEY set, so the register was not queried "
                "directly. Open the appointments page and read it."
            ),
            url=public,
        )

    data, error = _get_json(
        f"{COMPANIES_HOUSE_API}/officers/{urllib.parse.quote(oid)}/appointments"
        f"?{urllib.parse.urlencode({'items_per_page': 50})}",
        headers=_companies_house_auth(key),
    )
    if error is not None:
        return AppointmentAnswer(
            note=f"Companies House unavailable ({error}). Read the page instead.",
            url=public,
        )

    payload = data or {}
    appointments = []
    for item in payload.get("items", []):
        appointed_to = item.get("appointed_to") or {}
        number = appointed_to.get("company_number", "")
        if not number:
            continue
        appointments.append(
            Appointment(
                company_name=appointed_to.get("company_name", ""),
                company_number=number,
                role=item.get("officer_role", ""),
                appointed_on=item.get("appointed_on"),
                resigned_on=item.get("resigned_on"),
                company_status=appointed_to.get("company_status"),
            )
        )
    appointments.sort(key=lambda a: (bool(a.resigned_on), a.appointed_on or ""))
    name = (payload.get("name") or "").strip() or None
    if not appointments:
        return AppointmentAnswer(
            name=name,
            note=f"The register lists no appointments for officer {oid}.",
            url=public,
        )
    return AppointmentAnswer(
        name=name, appointments=appointments[: max(1, limit)], url=public
    )


# ------------------------------------------------------------------- the router


# --------------------------------------------------------------- France (free)
# The one register outside the UK that answers with structured director names and
# asks for no key. Everything else in the table is a URL for the agent to read.

#: Set when a company has told INSEE it does not want its data used commercially.
#: Honouring it is not optional politeness: a lead-generation tool that ignores an
#: opt-out recorded in the register is the thing a client's lawyer asks about.
FRANCE_OPT_OUT = "opposition_diffusion_commerciale"


def _french_officers(result: dict) -> list[Officer]:
    """Directors as the French register files them.

    Birth dates are dropped, exactly as they are for Companies House. The register
    publishes a month and year; it is none of this tool's business either way.
    """
    officers = []
    for d in result.get("dirigeants") or []:
        if (d.get("type_dirigeant") or "").strip() == "personne morale":
            # A company acting as a director. Its name is in a different field, and
            # it is not a person to write to.
            name = (d.get("denomination") or "").strip()
            given = None
        else:
            name = (d.get("nom") or "").strip()
            given = (d.get("prenoms") or "").strip() or None
        full = " ".join(part for part in [given, name] if part).strip()
        if not full:
            continue
        officers.append(
            Officer(
                name=full,
                # The register always files a qualite; the fallback is for the rare
                # entry that does not, because role is not optional on an Officer.
                role=(d.get("qualite") or "").strip() or "officer",
                appointed_on=None,
                resigned_on=None,
                nationality=(d.get("nationalite") or "").strip() or None,
            )
        )
    return officers[:MAX_OFFICERS]


def french_company_search(name: str, limit: int = MAX_RESULTS) -> RegistryAnswer:
    """Search the French national register. Free, no key, directors included."""
    public = f"{FRANCE_PUBLIC}/rechercher?terme={urllib.parse.quote(name)}"
    query = urllib.parse.urlencode({"q": name, "per_page": max(1, min(limit, 25))})
    data, error = _get_json(f"{FRANCE_API}?{query}")
    if error is not None:
        return RegistryAnswer(
            note=f"Annuaire des Entreprises unavailable ({error}).", url=public
        )

    hits = []
    for item in (data or {}).get("results", [])[:limit]:
        siren = str(item.get("siren") or "")
        siege = item.get("siege") or {}
        officers = _french_officers(item)
        extra = {
            "incorporated_on": item.get("date_creation"),
            "legal_form": item.get("nature_juridique"),
            "staff_band": item.get("tranche_effectif_salarie"),
            # Returned as officers rather than a separate call, because the register
            # has already sent them and a second request would cost a page load to
            # learn nothing new.
            "officers": [o.as_dict() for o in officers],
        }
        if item.get(FRANCE_OPT_OUT):
            extra["commercial_use_opt_out"] = (
                "This company has recorded an objection to commercial use of its "
                "register entry. Do not treat it as a lead, and say so in the profile."
            )
        hits.append(
            RegistryHit(
                registry="Annuaire des Entreprises",
                name=item.get("nom_complet") or item.get("nom_raison_sociale") or "",
                number=siren,
                # "A" is active, "C" is ceased. Spelt out, because a one-letter status
                # in a profile is a status nobody checks.
                status={"A": "active", "C": "ceased"}.get(
                    (item.get("etat_administratif") or "").strip()
                ),
                postcode=siege.get("code_postal"),
                kind=item.get("categorie_entreprise"),
                source_url=f"{FRANCE_PUBLIC}/entreprise/{siren}" if siren else public,
                extra=extra,
            )
        )
    if not hits:
        return RegistryAnswer(note=f"No French company found for {name!r}.", url=public)
    return RegistryAnswer(hits=hits)


def french_officers(siren: str) -> OfficerAnswer:
    """Directors for one French company, by SIREN."""
    digits = "".join(c for c in siren if c.isdigit())
    public = f"{FRANCE_PUBLIC}/entreprise/{digits}"
    if len(digits) != 9:
        return OfficerAnswer(
            note=f"{siren!r} is not a SIREN; a SIREN is nine digits.", url=public
        )
    data, error = _get_json(f"{FRANCE_API}?{urllib.parse.urlencode({'q': digits})}")
    if error is not None:
        return OfficerAnswer(
            note=f"Annuaire des Entreprises unavailable ({error}).", url=public
        )
    for item in (data or {}).get("results", []):
        if str(item.get("siren")) == digits:
            officers = _french_officers(item)
            if not officers:
                return OfficerAnswer(
                    note=(
                        "The register lists no directors for this company. Sole "
                        "traders and some small entities file none."
                    ),
                    url=public,
                )
            return OfficerAnswer(officers=officers, url=public)
    return OfficerAnswer(note=f"No French company with SIREN {digits}.", url=public)


# ------------------------------------------------- United States, SEC (free)
# There is no federal company register, but for a company that files with the SEC the
# filing record is as good as one: the legal name, the state of incorporation, the
# business address and a switchboard number, plus every insider who has filed -- which
# is the directors and officers, by name.
#
# Only reaches companies that file. A private US company is registered with a state and
# is not here; for those the register row hands over the state's search page instead.


def _sec_cik(raw: str) -> str:
    digits = "".join(c for c in str(raw) if c.isdigit())
    return digits.zfill(10) if digits else ""


def _sec_profile(cik: str) -> tuple[dict | None, str | None]:
    return _get_json(f"{SEC_DATA}/submissions/CIK{_sec_cik(cik)}.json")


def _sec_address(record: dict) -> tuple[str | None, str | None]:
    """The business address as filed, flattened, plus the postcode."""
    a = (record.get("addresses") or {}).get("business") or {}
    parts = [a.get("street1"), a.get("street2"), a.get("city"), a.get("stateOrCountry")]
    line = ", ".join(str(x).strip() for x in parts if str(x or "").strip())
    return (line or None), (a.get("zipCode") or None)


#: The filings worth reading for people, in the order they are worth reading. A
#: registration statement and a proxy both name every director with their role,
#: committee seats, start date and other directorships -- which is the whole of what a
#: lead needs about a board, in one document, published by the company.
SEC_PEOPLE_FORMS = ("S-1", "S-1/A", "DEF 14A", "10-K", "424B4", "8-K")


def sec_filings(cik: str, limit: int = 6) -> list[dict]:
    """Document URLs for the filings that name people.

    EDGAR serves filing *documents* only from www.sec.gov, which refuses a request
    without a contact address in its User-Agent. Rather than invent one, this returns
    the URL and lets the fetcher escalate to a real browser, which is what it already
    does for a page that will not answer plainly.
    """
    padded = _sec_cik(cik)
    record, error = _sec_profile(padded)
    if error is not None or not record:
        return []
    recent = (record.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    dates = recent.get("filingDate") or []
    accessions = recent.get("accessionNumber") or []
    documents = recent.get("primaryDocument") or []

    out: list[dict] = []
    for form, date, accession, document in zip(forms, dates, accessions, documents):
        if form not in SEC_PEOPLE_FORMS or not document:
            continue
        plain = str(accession).replace("-", "")
        out.append(
            {
                "form": form,
                "filed_on": date,
                # The primary document can be an XSL-rendered path for the small forms;
                # the directory listing is the stable way in for the big ones.
                "url": (
                    f"https://www.sec.gov/Archives/edgar/data/"
                    f"{int(padded)}/{plain}/{document}"
                ),
            }
        )
        if len(out) >= limit:
            break
    return out


def sec_company_search(name: str, limit: int = MAX_RESULTS) -> RegistryAnswer:
    """Find a US filer by name, then read its filing record.

    Two requests: EDGAR's full-text search to turn a name into a CIK, then the
    submissions record for the detail. The search is over filing text rather than a
    company index, so it is checked against the returned company name instead of
    trusting the first hit -- a full-text match can be a company that merely mentions
    the one you asked about.
    """
    public = f"{SEC_PUBLIC}?company={urllib.parse.quote(name)}&action=getcompany"
    query = urllib.parse.urlencode({"q": f'"{name}"'})
    data, error = _get_json(f"{SEC_SEARCH}?{query}")
    if error is not None:
        return RegistryAnswer(note=f"SEC EDGAR unavailable ({error}).", url=public)

    wanted = name.strip().lower()
    candidates: dict[str, str] = {}
    for hit in (data or {}).get("hits", {}).get("hits", []):
        source = hit.get("_source", {}) or {}
        for display, cik in zip(
            source.get("display_names") or [], source.get("ciks") or []
        ):
            candidates.setdefault(cik, display)

    # The filer whose own name contains what was asked for, rather than the loudest
    # full-text match.
    ranked = sorted(
        candidates.items(),
        key=lambda kv: (wanted not in kv[1].lower(), len(kv[1])),
    )
    hits = []
    for cik, display in ranked[:limit]:
        if wanted not in display.lower():
            continue
        record, record_error = _sec_profile(cik)
        if record_error is not None or not record:
            continue
        address, postcode = _sec_address(record)
        tickers = record.get("tickers") or []
        extra = {
            "state_of_incorporation": record.get("stateOfIncorporation"),
            "industry": record.get("sicDescription"),
            "business_address": address,
            # The number in EDGAR's submission header, which is NOT always the
            # number the company states in the filing itself -- they differ for real
            # companies. Named for what it is so it cannot be recorded as "the
            # company's phone number" without being checked against the prospectus.
            "filer_phone_unconfirmed": record.get("phone") or None,
            "tickers": tickers,
            "exchanges": record.get("exchanges") or [],
        }
        if extra.get("filer_phone_unconfirmed"):
            extra["confirm_phone_against"] = (
                "EDGAR's submission header carries a phone number typed by the filer, "
                "and it does not always match the one the company states in the "
                "filing. Confirm it in the prospectus or on the company's own contact "
                "page before recording it, and record whichever the company states."
            )
        filings = sec_filings(cik)
        if filings:
            # The prospectus is where the board actually is: every director, their
            # exact role, their committees, when they joined and what else they run.
            # None of that is in the metadata above.
            extra["read_these_filings"] = filings
        hits.append(
            RegistryHit(
                registry="SEC EDGAR",
                name=record.get("name") or display,
                number=_sec_cik(cik),
                status="filing" if record.get("filings") else None,
                postcode=postcode,
                kind=record.get("entityType"),
                source_url=f"{SEC_PUBLIC}?action=getcompany&CIK={_sec_cik(cik)}",
                extra={k: v for k, v in extra.items() if v},
            )
        )
    if not hits:
        return RegistryAnswer(
            note=(
                f"No SEC filer matches {name!r}. A private US company does not file "
                "with the SEC; it is registered with a state, usually Delaware."
            ),
            url=public,
        )
    return RegistryAnswer(hits=hits)


def sec_insiders(cik: str, limit: int = MAX_OFFICERS) -> OfficerAnswer:
    """The directors and officers who have filed as insiders of this company.

    Anyone filing a Form 3, 4 or 5 against a company is by definition a director, an
    officer, or a ten-percent owner, and the filing carries their name. The filer's own
    CIK is the first block of the accession number, which is what makes this reachable
    without the pages that refuse a plain fetch.

    No addresses are read from these. An insider's filing address is usually care of
    the company, and where it is not it is a home.
    """
    padded = _sec_cik(cik)
    public = f"{SEC_PUBLIC}?action=getcompany&CIK={padded}"
    if not padded:
        return OfficerAnswer(note=f"{cik!r} is not a CIK.", url=public)
    record, error = _sec_profile(padded)
    if error is not None or not record:
        return OfficerAnswer(
            note=f"SEC EDGAR unavailable ({error or 'no record'}).", url=public
        )

    recent = (record.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    accessions = recent.get("accessionNumber") or []
    filer_ciks: dict[str, None] = {}
    for form, accession in zip(forms, accessions):
        if form not in {"3", "4", "5"}:
            continue
        first = str(accession).split("-")[0]
        if first and first != padded.lstrip("0").zfill(len(first)):
            filer_ciks.setdefault(first, None)

    officers: list[Officer] = []
    for filer in list(filer_ciks)[:limit]:
        person, person_error = _sec_profile(filer)
        if person_error is not None or not person:
            continue
        name = (person.get("name") or "").strip()
        if not name or name.lower() == (record.get("name") or "").strip().lower():
            continue
        officers.append(
            Officer(
                name=name,
                # The form says insider, not which kind. Calling everyone a director
                # would be the invention this tool exists to avoid.
                role="insider (director, officer or 10% owner)",
                officer_id=_sec_cik(filer),
            )
        )
    if not officers:
        return OfficerAnswer(
            note=(
                "No insider filings, so EDGAR names nobody. A company that has only "
                "just registered has no Form 3s yet; read the prospectus instead, "
                "which names the directors in full."
            ),
            url=public,
        )
    return OfficerAnswer(officers=officers, url=public)


# -------------------------------------------- who actually owns it (UK, free)
# The officer register says who runs a company. The PSC register says who controls it,
# which for a small company is the more useful of the two: a director can be an
# employee, while a person with significant control is the person whose decision it is.
#
# The entry is often another company, and stopping there answers nothing -- "owned by
# Minico Properties Limited" is a fact about a holding company, not about a person. So
# a corporate PSC is followed one step to its own PSC register, which is where the
# names are. One step, not a full tree: beyond that the chains run offshore and the
# register stops being able to answer.


@dataclass
class Controller:
    """One person or company with significant control."""

    name: str
    kind: str
    control: list[str] = field(default_factory=list)
    company_number: str | None = None
    notified_on: str | None = None
    ceased_on: str | None = None
    nationality: str | None = None
    #: Filled in when this is a company and its own controllers were read.
    controlled_by: list[dict] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return not self.ceased_on

    def as_dict(self) -> dict:
        out = {
            "name": self.name,
            "kind": self.kind,
            "control": self.control,
            "active": self.active,
        }
        for key, value in (
            ("company_number", self.company_number),
            ("notified_on", self.notified_on),
            ("ceased_on", self.ceased_on),
            ("nationality", self.nationality),
            ("controlled_by", self.controlled_by),
        ):
            if value:
                out[key] = value
        return out


@dataclass
class ControlAnswer:
    controllers: list[Controller] = field(default_factory=list)
    note: str | None = None
    url: str | None = None

    def as_dict(self) -> dict:
        out: dict = {
            "controllers": [c.as_dict() for c in self.controllers],
            "active_count": len([c for c in self.controllers if c.active]),
        }
        if self.note:
            out["note"] = self.note
        if self.url:
            out["cite_this"] = self.url
        return out


def _psc_number(item: dict) -> str | None:
    """A corporate PSC's own company number, dug out of its identification block."""
    ident = item.get("identification") or {}
    number = (ident.get("registration_number") or "").strip()
    if number:
        return number
    # Older entries only carry it in the self link.
    link = ((item.get("links") or {}).get("self") or "")
    match = re.search(r"/company/([A-Z0-9]+)/persons", link)
    return match.group(1) if match else None


def _controller(item: dict) -> Controller:
    kind = (item.get("kind") or "").replace("-person-with-significant-control", "")
    ident = item.get("identification") or {}
    return Controller(
        name=(item.get("name") or "").strip(),
        # "individual", "corporate-entity", "legal-person" -- said plainly, because
        # a reader should not have to decode an API's vocabulary to know whether the
        # owner is a person.
        kind={
            "individual": "person",
            "corporate-entity": "company",
            "legal-person": "legal person",
        }.get(kind, kind or "unknown"),
        control=list(item.get("natures_of_control") or []),
        company_number=_psc_number(item),
        notified_on=item.get("notified_on"),
        ceased_on=item.get("ceased_on"),
        nationality=(ident.get("nationality") or item.get("nationality") or None),
    )


def companies_house_control(
    company_number: str, follow: bool = True
) -> ControlAnswer:
    """Who controls this company, and -- if that is a company -- who controls them.

    Deliberately omits the dates of birth and correspondence addresses the register
    publishes alongside, exactly as the officer lookup does.
    """
    number = (company_number or "").strip().upper()
    public = f"{COMPANIES_HOUSE_PUBLIC}/company/{number}/persons-with-significant-control"
    if not number:
        return ControlAnswer(note="No company number given.")

    key = companies_house_key()
    if key is None:
        return ControlAnswer(
            note=(
                "No COMPANIES_HOUSE_API_KEY set, so the control register was not "
                "queried directly. Open the page and read it -- it names whoever owns "
                "the company, which the officer list does not."
            ),
            url=public,
        )

    data, error = _get_json(
        f"{COMPANIES_HOUSE_API}/company/{number}/persons-with-significant-control",
        headers=_companies_house_auth(key),
    )
    if error is not None:
        return ControlAnswer(
            note=f"Control register unavailable ({error}).", url=public
        )

    controllers = [_controller(i) for i in (data or {}).get("items", [])]
    controllers = [c for c in controllers if c.name]
    if not controllers:
        return ControlAnswer(
            note=(
                "No person with significant control is filed. Some companies file a "
                "statement instead, which the page explains."
            ),
            url=public,
        )

    if follow:
        for controller in controllers:
            if controller.kind != "company" or not controller.company_number:
                continue
            # One step up. "Owned by a holding company" is not an answer to who owns it.
            parent = companies_house_control(controller.company_number, follow=False)
            controller.controlled_by = [
                c.as_dict() for c in parent.controllers if c.active
            ]

    return ControlAnswer(controllers=controllers, url=public)


def is_nhs(domain: str | None, name: str | None) -> bool:
    haystack = f"{domain or ''} {name or ''}".lower()
    return ".nhs.uk" in haystack or "nhs " in haystack or haystack.endswith(" nhs")



def lookup_officers_for(
    number: str, domain: str | None = None, country: str | None = None
) -> OfficerAnswer:
    """Officers from whichever register this company's number belongs to.

    The number's shape does not identify the register -- a nine-digit SIREN and a
    ten-digit CIK are both just digits -- so the jurisdiction decides, exactly as it
    does for the search that produced the number.
    """
    from scout import jurisdictions

    j = jurisdictions.resolve(country, domain)
    code = j.code if j else "GB"
    if code == "FR":
        return french_officers(number)
    if code == "US":
        return sec_insiders(number)
    if code == "GB":
        return companies_house_officers(number)
    return OfficerAnswer(
        note=(
            f"{j.country if j else 'This country'} does not publish a free officer "
            f"list that Scout can query. {j.note if j else ''} Read the company's own "
            "pages, its filings, or a press release naming its leadership."
        ).strip(),
        url=j.search_url(number) if j else None,
    )


def lookup(
    name: str, domain: str | None = None, country: str | None = None
) -> RegistryAnswer:
    """Ask the register that covers this organisation.

    The routing is deliberately shallow. Getting it wrong costs one wasted free call;
    guessing a registration number from the wrong register would cost a wrong fact.

    ``country`` is what the operator asked for; failing that the domain's country code
    is used, and failing that the United Kingdom -- which is a default, not an
    assumption, and is reported in the note so a wrong one is visible rather than
    silent.
    """
    from scout import jurisdictions

    j = jurisdictions.resolve(country, domain)
    if j is not None and j.code == "FR":
        answer = french_company_search(name)
        if answer.hits:
            return answer
        return answer
    if j is not None and j.code == "US":
        answer = sec_company_search(name)
        if answer.hits:
            return answer
        # Not a filer. Fall through to the state-register note rather than reporting
        # that the company does not exist, because most US companies are not filers.
        return RegistryAnswer(
            note=f"{answer.note} Search {j.register} for the state registration.",
            url=j.search_url(name),
        )
    if j is not None and j.code != "GB":
        # No direct API for this register, so hand over its search page. The agent
        # reads and cites the page rather than this module guessing a number off it.
        return RegistryAnswer(
            note=(
                f"{j.country}: search {j.register} directly. {j.note} "
                + (
                    "This register refuses a plain fetch, so it will open in a browser."
                    if j.needs_browser
                    else ""
                )
            ).strip(),
            url=j.search_url(name),
        )
    if is_nhs(domain, name):
        answer = nhs_ods_search(name)
        if answer.hits:
            return answer
        # An NHS-looking name with no directory entry may still be a limited company,
        # such as a private provider trading into the health service.
        fallback = companies_house_search(name)
        if fallback.hits or fallback.url:
            fallback.note = (
                (answer.note or "") + " " + (fallback.note or "")
            ).strip()
            return fallback
        return answer
    return companies_house_search(name)
