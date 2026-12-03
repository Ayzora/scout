"""One plain-English sentence per step, composed in one place.

The dashboard used to show the trace as a list of tool names. A tool name is what the
code calls a step, not what the agent is doing, and the step an operator most needs
explained was the least legible of the lot: a Chrome window appearing on their desk
with no indication that Scout had opened it, or why.

So the sentence is written here, server-side, once. The run page's live line and the
trace list read the same function, which means they cannot drift apart and the wording
can be pinned by a test. ``kind`` is for the interface to style by -- it is the only
thing here the frontend is allowed to branch on.
"""

from __future__ import annotations

from urllib.parse import urlparse

# What each kind means to a reader, loosely: where the agent is looking (read,
# browser, register, search), what it wrote down (record), and where it is in the job
# (plan, finish, problem).
KINDS = (
    "read", "browser", "register", "search", "record", "person",
    "blank", "plan", "finish", "problem", "other",
)


# Hosts whose domain name is not what anyone calls them. A register's URL is long and
# says nothing; its name is the useful part of the sentence.
_KNOWN_HOSTS = {
    "find-and-update.company-information.service.gov.uk": "Companies House",
    "api.company-information.service.gov.uk": "Companies House",
    "directory.spineservices.nhs.uk": "the NHS organisation directory",
    "en.wikipedia.org": "Wikipedia",
}


def host(url: str | None) -> str:
    """The site, as a person would name it."""
    if not url:
        return ""
    try:
        name = urlparse(url).netloc
    except ValueError:
        return ""
    if name in _KNOWN_HOSTS:
        return _KNOWN_HOSTS[name]
    return name.removeprefix("www.") or ""


def _page(url: str | None) -> str:
    """The site, with the path when the path is the point.

    "companies house" is where it is; "companies house, the officers page" is what it
    went there for, and on a register the path carries most of the meaning.
    """
    site = host(url)
    if not site:
        return "a page"
    # A named host is already the clearest thing to say; appending a path slug to
    # "Companies House" makes it worse, not more precise.
    if urlparse(url or "").netloc in _KNOWN_HOSTS:
        return site
    try:
        path = urlparse(url or "").path.strip("/")
    except ValueError:
        path = ""
    if not path:
        return site
    leaf = path.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ")
    leaf = leaf.removesuffix(".html").removesuffix(".aspx").removesuffix(".php")
    if not leaf or leaf.isdigit() or len(leaf) > 28 or leaf in _EMPTY_LEAVES:
        return site
    return f"{site}/{leaf}"


# Path endings that name the web server's filing system rather than the page.
_EMPTY_LEAVES = {"default", "index", "home", "en", "en gb", "uk", "page"}


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one}" if n == 1 else f"{n} {many or one + 's'}"


def _reason(step: dict) -> str:
    """Why a page had to be opened in a browser, in words rather than measurements.

    The recorded reason is a diagnostic -- "text is 0.011 of the HTML" -- which is the
    right thing to keep and the wrong thing to show someone wondering why a browser
    window just appeared.
    """
    data = step.get("input") if isinstance(step.get("input"), dict) else {}
    raw = (step.get("reason") or (data or {}).get("reason") or "").lower()
    if "challenge" in raw:
        return "the site asked for proof it was talking to a person"
    if "failed" in raw or "returned 4" in raw or "returned 5" in raw:
        return "the plain request was refused"
    if "still to render" in raw or "client-side" in raw or "renders itself" in raw:
        return "the page is empty until its JavaScript runs"
    return "the plain request did not come back readable"


def describe(step: dict) -> dict:
    """One step as a sentence, with a kind the interface can style by.

    ``step`` is a row as ``queries.get_steps`` shapes it: tool, input, url, output,
    escalated, reason.
    """
    tool = step.get("tool") or ""
    data = step.get("input") if isinstance(step.get("input"), dict) else {}
    data = data or {}
    url = step.get("url")

    if tool == "open_page":
        if step.get("escalated"):
            text = (
                f"Opened a Chrome window to read {_page(url)}"
                if data.get("browser_launched")
                else f"Read {_page(url)} in Chrome"
            )
            return {"kind": "browser", "text": f"{text} — {_reason(step)}."}
        if (step.get("output") or "").startswith("Navigation refused"):
            return {
                "kind": "problem",
                "text": f"Left {host(url) or 'a page'} alone — its robots.txt says not to.",
            }
        return {"kind": "read", "text": f"Read {_page(url)} directly, without a browser."}

    if tool == "browser_goto":
        verb = "Opened a Chrome window on" if data.get("browser_launched") else "Opened"
        return {
            "kind": "browser",
            "text": f"{verb} {_page(url)} in Chrome, to work with the page itself.",
        }
    if tool == "browser_snapshot":
        return {"kind": "browser", "text": f"Re-read {_page(url)} in Chrome."}
    if tool == "browser_click":
        return {"kind": "browser", "text": f"Clicked through to {_page(url)} in Chrome."}
    if tool == "browser_type":
        return {"kind": "browser", "text": f"Typed into a box on {_page(url)}."}
    if tool == "browser_scroll":
        return {"kind": "browser", "text": f"Scrolled down {_page(url)}."}
    if tool == "browser_back":
        return {"kind": "browser", "text": "Went back to the previous page."}
    if tool == "browser_find_links":
        return {
            "kind": "browser",
            "text": f"Looked at what {host(url) or 'the site'} links to, "
                    "rather than guessing addresses.",
        }

    if tool == "lookup_registry":
        name = data.get("name")
        return {
            "kind": "register",
            "text": f"Asked the company register about “{name}”." if name
                    else "Asked the company register.",
        }
    if tool == "lookup_officers":
        number = data.get("company_number")
        return {
            "kind": "register",
            "text": (
                f"Asked the register who the directors of company {number} are."
                if number else "Asked the register for the directors."
            ),
        }
    if tool == "lookup_appointments":
        who = data.get("name")
        return {
            "kind": "register",
            "text": (
                f"Asked the register what else {who} runs."
                if who else "Asked the register what else this director runs."
            ),
        }

    if tool == "record_findings":
        fields = [f for f in (data.get("fields") or []) if f]
        n = data.get("count") or len(fields)
        where = host(url)
        shown = ", ".join(fields[:4]) + ("…" if len(fields) > 4 else "")
        text = f"Wrote down {_count(int(n or 0), 'claim')}"
        if where:
            text += f" from {where}"
        if shown:
            text += f": {shown}"
        return {"kind": "record", "text": text + "."}

    if tool == "record_person":
        name = data.get("name") or "someone"
        role = data.get("role")
        return {
            "kind": "person",
            "text": f"Found {name}{f', {role}' if role else ''}.",
        }

    if tool == "mark_unknown":
        field = data.get("field") or "a field"
        return {
            "kind": "blank",
            "text": f"Could not establish {field}, and said so rather than guessing.",
        }

    if tool == "note_followup":
        entity = data.get("entity") or "another company"
        return {
            "kind": "other",
            "text": f"Flagged {entity} as worth a look of its own.",
        }

    if tool == "finish_research":
        return {"kind": "finish", "text": "Finished this line of research."}

    if step.get("type") == "error":
        return {"kind": "problem", "text": step.get("output") or "Something went wrong."}

    # An unknown tool is still worth a line. Showing its name is honest about the gap;
    # showing nothing would read as a stall.
    return {"kind": "other", "text": tool.replace("_", " ") or "Working."}


# What to say when there is no step yet. A blank space during the first few seconds of
# a run reads as a hang, and the planning call genuinely has no page to show.
PHASES = {
    "pending": {"kind": "plan", "text": "Queued."},
    "running": {
        "kind": "plan",
        "text": "Deciding what is worth researching about this company.",
    },
    "done": {"kind": "finish", "text": "Finished."},
    "failed": {"kind": "problem", "text": "Stopped before finishing."},
    "blocked": {"kind": "problem", "text": "The site refused access, which was recorded."},
}


def phase(status: str | None) -> dict:
    return PHASES.get(status or "", {"kind": "other", "text": ""})
