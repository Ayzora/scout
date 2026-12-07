"""Signed-in sites, and the sessions that keep them signed in.

Some of what a lead list needs is only published behind a sign-in. The people a
ten-person firm employs are on LinkedIn and nowhere else: a company register names
its directors and no one else, and a company website names whoever it feels like.
Scout will not guess at those people, so without a session it reports a blank.

The bargain here is deliberate and narrow. The operator signs in as themselves, in a
browser window they can see, and Scout keeps the resulting cookie for thirty days. It
never sees a password, never stores one, and never signs in on its own. What it keeps
is what a browser keeps.

Three things follow from a session existing, and all three are the operator's choice
rather than Scout's:

* A site whose ``robots.txt`` refuses every automated reader is read anyway, for that
  host only. LinkedIn's is ``Disallow: /`` for everyone, so a session without this is
  a session that still reads nothing.
* The evidence behind a claim becomes a page the reader of a dossier may not be able
  to open. Scout already classes these hosts as the lowest source tier, and
  ``scout verify`` re-reads without the session, so an authenticated page shows up
  there as one that would not load. That is the honest answer and it needs no new flag.
* The account carries the risk, not the tool. Hence the per-run page cap below.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

#: How long a saved session is honoured. A sign-in the operator did last quarter is
#: not consent to use their account today, and the cookie usually dies before this
#: anyway -- the point of the limit is that it expires on a date they were told.
SESSION_TTL_DAYS = 30

#: Pages one run may read on a connected site. A run that opens fifty profiles is
#: indistinguishable from scraping, and the account it would cost is the operator's.
MAX_PAGES_PER_RUN = 12


@dataclass(frozen=True)
class Connector:
    """A site Scout can be signed in to."""

    name: str
    label: str
    login_url: str
    #: The cookie whose presence means the sign-in finished. Polled rather than
    #: watching for a URL, because a sign-in can end on a feed, an interstitial or a
    #: "remember this device" page, and all three are done.
    signal_cookie: str
    #: Hosts this session applies to, as suffixes. LinkedIn serves the same account
    #: from uk.linkedin.com, www.linkedin.com and others.
    hosts: tuple[str, ...]
    #: Why anyone would connect it, shown in the interface.
    reason: str


CONNECTORS: dict[str, Connector] = {
    "linkedin": Connector(
        name="linkedin",
        label="LinkedIn",
        login_url="https://www.linkedin.com/login",
        signal_cookie="li_at",
        hosts=("linkedin.com",),
        reason=(
            "Lets Scout look for the LinkedIn profiles of the people at a company. "
            "It only uses the sign-in cookie and cannot see your own profile."
        ),
    ),
}


def _dir(settings) -> Path:
    return Path(settings.data_dir) / "sessions"


def path_for(settings, name: str) -> Path:
    return _dir(settings) / f"{name}.json"


def _read(settings, name: str) -> dict[str, Any] | None:
    try:
        return json.loads(path_for(settings, name).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def save(settings, name: str, storage_state: dict) -> datetime:
    """Keep a signed-in session, readable only by its owner. Returns its expiry."""
    if name not in CONNECTORS:
        raise KeyError(name)
    now = datetime.now(UTC)
    expires = now + timedelta(days=SESSION_TTL_DAYS)
    target = path_for(settings, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "connector": name,
        "saved_at": now.isoformat(),
        "expires_at": expires.isoformat(),
        "storage_state": storage_state,
    }
    # Written then moved, so a crash midway leaves the old session rather than a
    # half-written file that reads as corrupt.
    tmp = target.with_suffix(".partial")
    body = json.dumps(payload)
    tmp.write_text(body, encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(target)
    os.chmod(target, 0o600)
    return expires


def _expiry(record: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(record["expires_at"])
    except (KeyError, TypeError, ValueError):
        return None


def status(settings, name: str) -> dict[str, Any]:
    """What the interface needs to say about one connector."""
    connector = CONNECTORS[name]
    base = {
        "name": connector.name,
        "label": connector.label,
        "reason": connector.reason,
        "connected": False,
        "expires_at": None,
        "days_left": None,
        "expired": False,
    }
    record = _read(settings, name)
    if record is None:
        return base
    expires = _expiry(record)
    if expires is None:
        return base
    left = expires - datetime.now(UTC)
    expired = left.total_seconds() <= 0
    base.update(
        {
            "connected": not expired,
            "expired": expired,
            "expires_at": expires.isoformat(),
            # Rounded up, so the last day reads as "1 day left" rather than "0".
            "days_left": max(0, -(-int(left.total_seconds()) // 86400)),
        }
    )
    return base


def load(settings, name: str) -> dict | None:
    """The storage state to hand Playwright, or None when there is none to use."""
    record = _read(settings, name)
    if record is None:
        return None
    expires = _expiry(record)
    if expires is None or expires <= datetime.now(UTC):
        return None
    state = record.get("storage_state")
    return state if isinstance(state, dict) else None


def forget(settings, name: str) -> bool:
    """Delete a saved session. True when there was one."""
    try:
        path_for(settings, name).unlink()
        return True
    except OSError:
        return False


def live(settings) -> list[str]:
    """Connector names with a session that may be used right now."""
    return [n for n in CONNECTORS if load(settings, n) is not None]


def exempt_hosts(settings) -> frozenset[str]:
    """Hosts whose robots.txt is set aside because the operator is signed in.

    Only these, and only while the session lasts. A site that refuses robots and
    which nobody has signed in to stays refused.
    """
    hosts: list[str] = []
    for name in live(settings):
        hosts.extend(CONNECTORS[name].hosts)
    return frozenset(hosts)


def merged_state(settings) -> dict | None:
    """Every live session in one Playwright storage state, or None if there are none.

    Cookies carry their own domain, so one context holding several sites' cookies
    still sends each site only its own.
    """
    cookies: list[dict] = []
    origins: list[dict] = []
    for name in live(settings):
        state = load(settings, name) or {}
        cookies.extend(state.get("cookies") or [])
        origins.extend(state.get("origins") or [])
    if not cookies and not origins:
        return None
    return {"cookies": cookies, "origins": origins}


def host_matches(host: str, connector: Connector) -> bool:
    host = (host or "").lower().removeprefix("www.")
    return any(host == h or host.endswith("." + h) for h in connector.hosts)


def connector_for(url: str) -> Connector | None:
    """The connector a URL belongs to, if any."""
    from urllib.parse import urlparse

    host = (urlparse(url).netloc or "").lower().split(":")[0]
    for connector in CONNECTORS.values():
        if host_matches(host, connector):
            return connector
    return None


class SignInTimeout(RuntimeError):
    """Nobody finished signing in before the window closed."""


def connect(
    settings,
    name: str,
    timeout_s: int = 300,
    on_status=None,
) -> dict[str, Any]:
    """Open a window, let a person sign in, and keep the session.

    Headed whatever the run setting says: the whole point is that the operator sees
    the page they are typing their password into, and types it into the real site
    rather than into anything Scout drew.
    """
    from playwright.sync_api import sync_playwright

    connector = CONNECTORS[name]
    say = on_status or (lambda _message: None)
    say(f"Opening {connector.label}. Sign in in the window that appears.")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        context = browser.new_context(
            viewport={"width": 1180, "height": 860}, locale="en-GB"
        )
        page = context.new_page()
        try:
            page.goto(connector.login_url, wait_until="domcontentloaded")
        except Exception as exc:  # noqa: BLE001 - the site, not us
            browser.close()
            raise RuntimeError(f"could not open {connector.label}: {exc}") from exc

        deadline = datetime.now(UTC) + timedelta(seconds=timeout_s)
        state: dict | None = None
        while datetime.now(UTC) < deadline:
            try:
                names = {c.get("name") for c in context.cookies()}
            except Exception:  # noqa: BLE001 - window closed under us
                break
            if connector.signal_cookie in names:
                # Let the sign-in settle before taking the cookies, or a redirect
                # still in flight can be captured half-done.
                page.wait_for_timeout(1_500)
                state = context.storage_state()
                break
            page.wait_for_timeout(1_000)

        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass

    if state is None:
        raise SignInTimeout(
            f"no {connector.label} sign-in was completed within "
            f"{timeout_s // 60} minutes"
        )
    expires = save(settings, name, state)
    say(f"{connector.label} connected until {expires.date().isoformat()}.")
    return status(settings, name)
