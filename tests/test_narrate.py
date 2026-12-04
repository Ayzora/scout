"""What the dashboard says the agent is doing.

The wording is pinned here because it is the only part of this project an operator
reads while it is running, and because one sentence in it does real work: the one that
claims the Chrome window which has just appeared on their screen. A trace of tool names
left that window unexplained, which is the complaint these tests exist to keep fixed.
"""

from __future__ import annotations

import pytest

from scout.api.narrate import KINDS, describe, host, phase

# The measured reasons the fetcher actually records, with the plain words each should
# turn into. The recorded reason is a diagnostic and stays in the database; it is not
# what you show someone wondering why their browser just opened.
ESCALATION_REASONS = [
    ("text is 0.011 of the HTML -- mostly script, so the content is rendered "
     "client-side", "JavaScript"),
    ("only 300 characters of text in 240000 of HTML -- the page renders itself with "
     "JavaScript", "JavaScript"),
    ("the page is a single-page-app container with only 950 characters in it, so most "
     "of it is still to render", "JavaScript"),
    ("the response looks like a bot challenge ('just a moment')", "challenged"),
    ("plain fetch failed (URLError: no route)", "refused"),
    ("plain fetch returned 403", "refused"),
]


def _step(tool, **kw):
    step = {"tool": tool, "type": "tool_result", "input": {}, "url": None}
    step.update(kw)
    return step


# ------------------------------------------------------------------ the browser


def test_the_step_that_opens_chrome_says_so_in_those_words():
    """The whole point. An operator watching a window appear has to be able to tell,
    from the page, that Scout opened it."""
    said = describe(_step(
        "open_page",
        url="https://example.co/app",
        escalated=True,
        input={"escalated": True, "browser_launched": True,
               "reason": "only 300 characters of text -- renders itself with JavaScript"},
    ))
    assert said["kind"] == "browser"
    assert "Chrome window" in said["text"]
    assert "example.co" in said["text"]


def test_a_later_browser_page_does_not_claim_to_open_a_second_window():
    """One window is reused for the whole company. Saying "opened a window" each time
    would teach the operator to expect windows that never appear."""
    said = describe(_step(
        "open_page", url="https://example.co/team", escalated=True,
        input={"escalated": True, "browser_launched": False, "reason": "403"},
    ))
    assert "Chrome window" not in said["text"]
    assert "in Chrome" in said["text"]


@pytest.mark.parametrize("reason,expected", ESCALATION_REASONS)
def test_every_recorded_reason_becomes_plain_words(reason, expected):
    said = describe(_step(
        "open_page", url="https://example.co/", escalated=True,
        input={"escalated": True, "reason": reason},
    ))
    assert expected in said["text"]
    assert "0.011" not in said["text"] and "HTML" not in said["text"]


def test_a_plain_read_is_not_described_as_a_browser_step():
    """The counterpart claim, and the one that makes the cost story legible: a read
    with no browser is a different kind, so the interface styles it differently."""
    said = describe(_step("open_page", url="https://example.co/about"))
    assert said["kind"] == "read"
    assert "Chrome" not in said["text"]
    assert "example.co/about" in said["text"]


# ------------------------------------------------------------------- the rest


def test_a_register_is_named_rather_than_spelled_out_as_a_domain():
    """Nobody calls it find-and-update.company-information.service.gov.uk."""
    assert host("https://find-and-update.company-information.service.gov.uk/company/1") \
        == "Companies House"
    said = describe(_step(
        "record_findings",
        url="https://find-and-update.company-information.service.gov.uk/company/1",
        input={"count": 2, "fields": ["legal_name", "registration_number"]},
    ))
    assert "Companies House" in said["text"]
    assert "gov.uk" not in said["text"]


def test_an_officer_lookup_is_described_as_asking_who_runs_it():
    said = describe(_step("lookup_officers", input={"company_number": "00000001"}))
    assert said["kind"] == "register"
    assert "directors" in said["text"] and "00000001" in said["text"]


def test_a_person_is_reported_by_name_and_role():
    said = describe(_step("record_person", input={"name": "Jordan Blake",
                                                  "role": "Finance Director"}))
    assert said == {"kind": "person", "text": "Found Jordan Blake, Finance Director."}


def test_an_honest_blank_is_described_as_a_result_not_a_failure():
    said = describe(_step("mark_unknown", input={"field": "revenue",
                                                 "reason": "not in the filings"}))
    assert said["kind"] == "blank"
    assert "revenue" in said["text"]


def test_a_robots_refusal_reads_as_a_decision_rather_than_an_error():
    said = describe(_step("open_page", url="https://example.co/private",
                          output="Navigation refused: robots.txt disallows it."))
    assert said["kind"] == "problem"
    assert "robots.txt" in said["text"]


def test_an_unrecognised_tool_still_produces_a_line():
    """Silence in a live view reads as a hang, so an unknown step says something."""
    said = describe(_step("some_new_tool", input={}))
    assert said["text"] and said["kind"] in KINDS


def test_a_path_that_names_the_web_server_is_dropped():
    """'example.co/default' is the filing system, not the page."""
    said = describe(_step("open_page", url="https://example.co/investors/default.aspx"))
    assert "default" not in said["text"]
    assert "example.co" in said["text"]


def test_every_kind_is_one_the_stylesheet_knows_about():
    tools = [
        "open_page", "browser_goto", "browser_snapshot", "browser_click",
        "browser_type", "browser_scroll", "browser_back", "browser_find_links",
        "lookup_registry", "lookup_officers", "lookup_appointments",
        "record_findings", "record_person", "mark_unknown", "note_followup",
        "finish_research",
    ]
    for tool in tools:
        assert describe(_step(tool))["kind"] in KINDS, tool
    for status in ("pending", "running", "done", "failed", "blocked"):
        assert phase(status)["kind"] in KINDS


def test_a_company_with_no_steps_yet_is_not_described_as_idle():
    """The planning call takes a few seconds and touches no page. A blank line there
    is the single most alarming thing a run can show."""
    assert phase("running")["text"]
    assert phase("running")["kind"] == "plan"
