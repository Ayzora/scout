"""Signed-in sites: the session store, the expiry, and what a session licences.

Scout's promise is that every claim points at a page the reader can open. A session
breaks that for one site, deliberately and at the operator's request, so the rules
around it are the ones worth pinning: it expires on a date, it is readable only by
its owner, it sets aside robots.txt for that host and no other, and verification
still asks as a stranger.

No account is used here. The sessions are fabricated cookies and the hosts are
examples; nothing in this file talks to a real site.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from scout.agent.prompts import signed_in_section, system_prompt
from scout.api.app import create_app
from scout.browser import connections as conn
from scout.browser.session import BrowserSession
from scout.config import load_settings
from scout.db.session import init_db, reset_engine

STATE = {
    "cookies": [
        {
            "name": "li_at",
            "value": "not-a-real-cookie",
            "domain": ".linkedin.com",
            "path": "/",
        }
    ],
    "origins": [],
}


@pytest.fixture
def settings(tmp_path):
    return replace(load_settings(), data_dir=tmp_path)


# ------------------------------------------------------------------ the store


def test_a_saved_session_is_live_and_dated(settings):
    expires = conn.save(settings, "linkedin", STATE)
    state = conn.status(settings, "linkedin")
    assert state["connected"] is True
    assert state["expired"] is False
    # Thirty days, because an operator who signed in last quarter has not consented
    # to their account being used today.
    assert state["days_left"] == conn.SESSION_TTL_DAYS
    # A window, not a day count: timedelta.days truncates and the clock may not move.
    remaining = expires - datetime.now(UTC)
    assert timedelta(days=conn.SESSION_TTL_DAYS - 1) < remaining
    assert remaining <= timedelta(days=conn.SESSION_TTL_DAYS)
    assert conn.load(settings, "linkedin") == STATE


def test_nothing_is_connected_before_anybody_signs_in(settings):
    state = conn.status(settings, "linkedin")
    assert state["connected"] is False
    assert state["days_left"] is None
    assert conn.load(settings, "linkedin") is None
    assert conn.live(settings) == []
    assert conn.exempt_hosts(settings) == frozenset()


def test_a_session_past_its_date_is_not_used(settings):
    """The whole value of the limit is that it is enforced, not displayed."""
    conn.save(settings, "linkedin", STATE)
    path = conn.path_for(settings, "linkedin")
    record = json.loads(path.read_text())
    record["expires_at"] = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    path.write_text(json.dumps(record))

    assert conn.load(settings, "linkedin") is None
    assert conn.live(settings) == []
    assert conn.exempt_hosts(settings) == frozenset()
    state = conn.status(settings, "linkedin")
    assert state["connected"] is False
    # Reported as expired rather than absent, so the interface can offer to renew it
    # instead of pretending nobody ever connected.
    assert state["expired"] is True


@pytest.mark.skipif(
    os.name == "nt",
    reason=(
        "Windows has no POSIX mode bits: os.chmod there only toggles the read-only "
        "flag, so 0o600 cannot be asserted. Access is governed by the ACL the file "
        "inherits from its folder instead, which this cannot read."
    ),
)
def test_the_session_file_is_not_readable_by_everyone(settings):
    """It is a live login to somebody's account."""
    conn.save(settings, "linkedin", STATE)
    mode = conn.path_for(settings, "linkedin").stat().st_mode
    assert mode & 0o077 == 0, "the session is group- or world-readable"


def test_a_session_can_be_forgotten(settings):
    conn.save(settings, "linkedin", STATE)
    assert conn.forget(settings, "linkedin") is True
    assert conn.load(settings, "linkedin") is None
    # Forgetting what was never there is not an error.
    assert conn.forget(settings, "linkedin") is False


def test_a_half_written_session_leaves_the_old_one_alone(settings):
    """Written to a temporary name and moved, so a crash cannot corrupt a session."""
    conn.save(settings, "linkedin", STATE)
    leftovers = list(conn.path_for(settings, "linkedin").parent.glob("*.partial"))
    assert leftovers == []


def test_an_unknown_connector_is_refused_rather_than_invented(settings):
    with pytest.raises(KeyError):
        conn.save(settings, "myspace", STATE)


# ------------------------------------------------------- what a session licences


def test_robots_is_set_aside_only_for_the_site_signed_in_to(settings, tmp_path):
    """LinkedIn answers Disallow: / to everyone, so a session without this reads
    nothing. A site nobody signed in to is still refused."""
    conn.save(settings, "linkedin", STATE)
    session = BrowserSession(
        screenshot_dir=tmp_path,
        robots_exempt=conn.exempt_hosts(settings),
    )
    assert session.signed_in_for("https://www.linkedin.com/in/someone")
    assert session.signed_in_for("https://uk.linkedin.com/company/example/people")
    assert not session.signed_in_for("https://example.co/about")
    assert not session.signed_in_for("https://notlinkedin.com/in/someone")


def test_a_run_with_no_session_gets_a_clean_browser(settings, tmp_path):
    assert conn.merged_state(settings) is None
    session = BrowserSession(screenshot_dir=tmp_path)
    assert session.storage_state is None
    assert session.robots_exempt == frozenset()
    assert not session.signed_in_for("https://www.linkedin.com/in/someone")


def test_cookies_from_every_live_session_are_handed_over_together(settings):
    conn.save(settings, "linkedin", STATE)
    merged = conn.merged_state(settings)
    assert merged is not None
    assert [c["name"] for c in merged["cookies"]] == ["li_at"]


def test_a_url_is_matched_to_the_site_it_belongs_to():
    assert conn.connector_for("https://uk.linkedin.com/in/x").name == "linkedin"
    assert conn.connector_for("https://example.co/team") is None


# ---------------------------------------------------------------- the prompt


def test_the_agent_is_told_nothing_about_a_site_nobody_connected():
    """The default has to be the strict one: permission comes from a person signing
    in, not from the tool deciding it would be useful."""
    assert signed_in_section([], 12) == ""
    prompt = system_prompt("browser")
    assert "Sites you are signed in to" not in prompt
    assert "Never log in, and never try to" in prompt


def test_a_connected_site_is_named_with_its_limits():
    prompt = system_prompt("browser", ["LinkedIn"], 9)
    assert "Sites you are signed in to" in prompt
    assert "LinkedIn" in prompt
    # The cap travels with the permission, or the permission is unbounded.
    assert "at most 9 pages" in prompt
    # The limits that keep it from becoming a scraper.
    assert "Do not export, download, or page through lists" in prompt
    assert "Still never guess" in prompt
    assert "Never record anything the operator's account can see but the public" in prompt


def test_the_cacheable_part_of_the_prompt_does_not_move(settings):
    """The signed-in paragraph goes last so the shared rules stay byte-identical,
    because they are the half that is cached between branches."""
    assert system_prompt("browser", ["LinkedIn"]).startswith(system_prompt("browser"))


# ------------------------------------------------------------------- the api


@pytest.fixture
def client(settings):
    reset_engine()
    init_db(settings)
    with TestClient(create_app(settings)) as c:
        yield c
    reset_engine()


def test_the_dashboard_can_see_what_is_connected(client, settings):
    body = client.get("/api/connections").json()
    assert body["ttl_days"] == conn.SESSION_TTL_DAYS
    assert [c["name"] for c in body["connectors"]] == ["linkedin"]
    assert body["connectors"][0]["connected"] is False
    assert body["connecting"] is None

    conn.save(settings, "linkedin", STATE)
    after = client.get("/api/connections/linkedin").json()
    assert after["connected"] is True
    assert after["days_left"] == conn.SESSION_TTL_DAYS


def test_a_session_can_be_dropped_from_the_dashboard(client, settings):
    conn.save(settings, "linkedin", STATE)
    body = client.delete("/api/connections/linkedin").json()
    assert body["forgotten"] is True
    assert body["connected"] is False
    assert conn.load(settings, "linkedin") is None


def test_a_site_scout_has_no_connector_for_is_a_404(client):
    assert client.get("/api/connections/myspace").status_code == 404
    assert client.post("/api/connections/myspace/connect").status_code == 404
    assert client.delete("/api/connections/myspace").status_code == 404


def test_nobody_signs_in_while_a_run_is_in_progress(client, monkeypatch):
    """Signing in needs the browser, and the run is using it."""
    monkeypatch.setattr("scout.api.app._is_running", lambda app: True)
    r = client.post("/api/connections/linkedin/connect")
    assert r.status_code == 409
    assert "in progress" in r.json()["detail"]
    # And a session in use is not pulled out from under the run.
    assert client.delete("/api/connections/linkedin").status_code == 409


def test_the_key_itself_is_never_in_what_the_dashboard_is_sent(client, settings):
    """A session cookie is a live login. The dashboard needs its dates, not its
    contents."""
    conn.save(settings, "linkedin", STATE)
    body = client.get("/api/connections").text
    assert "not-a-real-cookie" not in body
    assert "li_at" not in body


def test_the_people_brief_is_told_to_go_and_look(settings):
    """Permission in the system prompt changed nothing on a real run.

    The brief is an ordered list of places to look, and a site that is not on the
    list does not get visited however allowed it is: a signed-in run read the
    company's own site and the register, exactly as the signed-out run had, and
    never opened LinkedIn once. So the step lives in the brief.
    """
    from scout.agent.branches import build_branch_brief
    from scout.agent.plan import BranchName, BranchPlan

    def brief(area: str, signed_in):
        plan = BranchPlan(
            name=area, question="Who runs it?", priority=1, rationale="because"
        )
        return build_branch_brief(
            domain="example.co",
            name=None,
            branch=plan,
            requested_fields=[],
            icp=None,
            allow_followups=False,
            signed_in=signed_in,
        )

    told = brief(BranchName.PEOPLE.value, ["LinkedIn"])
    assert "## Also do this" in told
    assert "the list of people who give this company as their employer" in told
    assert "`profile_url`" in told
    # The guard travels with the instruction.
    assert "Same name at another company is a wrong answer" in told
    assert "do not page through search results or export anything" in told

    # Nothing connected, nothing said.
    assert "## Also do this" not in brief(BranchName.PEOPLE.value, None)
    # And it belongs to the branch whose job this is, not to every branch.
    assert "## Also do this" not in brief(BranchName.IDENTITY.value, ["LinkedIn"])


def test_a_signed_in_run_is_actually_sent_the_limits(settings):
    """The branch has to send the prompt that carries them, not the plain one.

    This reverted once in an unwritten patch: the prompt builder kept its tests and
    went on passing, while the branch sent the prompt without the section, so a run
    with a live session got the permission from its brief and none of the caps.
    """
    from scout.agent.branches import _system_prompt_for

    assert "Sites you are signed in to" not in _system_prompt_for(settings)

    conn.save(settings, "linkedin", STATE)
    prompt = _system_prompt_for(settings)
    assert "Sites you are signed in to" in prompt
    assert "LinkedIn" in prompt
    assert f"at most {conn.MAX_PAGES_PER_RUN} pages" in prompt


def test_the_linkedin_step_does_not_hang_on_a_condition():
    """It was conditional once, and the condition was read as already satisfied.

    A branch recorded five directors from the register, found a switchboard and a
    shared inbox on the contact page, and finished without opening LinkedIn: it had
    "a way to reach" someone, so the conditional never fired. A number that reaches
    the company is not a route to a named director, so the step says to go anyway.
    """
    from scout.agent.branches import _people_signed_in_step

    step = _people_signed_in_step(["LinkedIn"])

    assert "on every run" in step
    assert "before you finish" in step
    # The two things that previously talked it out of going.
    assert "switchboard" in step
    assert "does not settle this" in step
    assert "When you have a name with no way to reach it" not in step


def test_the_people_branch_is_given_room_for_the_extra_stop(settings):
    """Wording alone did not get the branch there; budget did.

    Told the standard budget, the branch spent it on the register and the contact
    page and then wrote "LinkedIn was not opened this run (budget exhausted)" in its
    own summary. It meant to go and had no room left, so a signed-in people branch
    is given room for the stop the other branches do not have.
    """
    from scout.agent.branches import SIGNED_IN_BUDGET_BONUS, _branch_budget
    from scout.agent.plan import BranchName

    base = settings.task_budget_tokens
    assert _branch_budget(settings, BranchName.PEOPLE) == base

    conn.save(settings, "linkedin", STATE)

    assert _branch_budget(settings, BranchName.PEOPLE) == base + SIGNED_IN_BUDGET_BONUS
    # Only the branch that carries the extra stop.
    assert _branch_budget(settings, BranchName.PRODUCTS) == base
