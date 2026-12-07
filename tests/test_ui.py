"""The dashboard, loaded in a real browser.

The page is plain HTML and JavaScript with no build step, so nothing type-checks it.
These tests are the compiler: they serve a database, open the page in Chromium, and
fail on a console error or on a view that did not render. Without them a typo in a
template string would only be found by looking.
"""

from __future__ import annotations

import os
import socket
import threading
from dataclasses import replace

import pytest
import uvicorn

from scout.api.app import create_app
from scout.config import load_settings
from scout.db import models as m
from scout.db.session import init_db, reset_engine, session_scope


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """A real server over a small, finished run.

    The key is cleared for the whole module. Without that the page behaves one way
    on a machine that has one and another way in CI, and the suite passes or fails
    depending on whose shell it ran in.
    """
    tmp = tmp_path_factory.mktemp("ui")
    previous = os.environ.pop("ANTHROPIC_API_KEY", None)
    settings = replace(load_settings(), data_dir=tmp)
    reset_engine()
    init_db(settings)

    with session_scope(settings) as s:
        company = m.Company(domain="example.co")
        run = m.Run(label="demo", model="claude-haiku-5-5", effort="medium",
                    engine="browser", status=m.Status.DONE.value,
                    objectives="who runs it and what it sells",
                    icp={"sector": "UK mobility"})
        s.add_all([company, run])
        s.flush()
        cr = m.CompanyRun(run_id=run.id, company_id=company.id,
                          status=m.Status.DONE.value, cost_usd=0.0369,
                          duration_s=187.0, summary="Example Co runs UK bike share.")
        s.add(cr)
        s.flush()
        branch = m.Branch(company_run_id=cr.id, name="identity", depth=1,
                          status=m.Status.DONE.value, question="Legal entity?",
                          cost_usd=0.01, web_searches=0, summary="EXAMPLE HOLDINGS LTD.")
        s.add(branch)
        s.flush()
        for field, value, url in (
            ("legal_name", '"EXAMPLE HOLDINGS LTD."',
             "https://find-and-update.company-information.service.gov.uk/company/1"),
            # Recorded the way a real run records it, caveat and all.
            ("trading_name", '"Example Co (site header reads EXAMPLE.CO)"',
             "https://example.co/"),
            ("contact_email", '"hello@example.co"', "https://example.co/contact"),
            ("board_page_date", '"reviewed 2026"', "https://example.co/about"),
        ):
            f = m.Finding(company_run_id=cr.id, field=field, value=value,
                          kind="fact", branch_id=branch.id)
            s.add(f)
            s.flush()
            s.add(m.Evidence(finding_id=f.id, source_url=url,
                             quote="a sentence from the page"))
        person = m.Person(company_run_id=cr.id, name="Jordan Blake", role="Director")
        s.add(person)
        s.flush()
        s.add(m.Evidence(person_id=person.id, source_url="https://example.co/team",
                         quote="Jordan Blake"))
        # One reachable person from a weak source and one named person with no route,
        # which is what the panel has to order and flag.
        listed = m.Person(company_run_id=cr.id, name="Sam Okonkwo",
                          role="Head of Sales",
                          contact={"phone": "0121 496 0011",
                                   "profile": "https://www.linkedin.com/in/sam"})
        s.add(listed)
        s.flush()
        s.add(m.Evidence(person_id=listed.id,
                         source_url="https://www.endole.co.uk/company/1",
                         quote="Sam Okonkwo, Head of Sales"))
        # A citation to a page the run never opened: the state the whole provenance
        # flag exists for, and the one a screenshot has to be able to show.
        unread = m.Finding(company_run_id=cr.id, field="registration_number",
                           value='"12345678"', kind="fact", branch_id=branch.id)
        s.add(unread)
        s.flush()
        s.add(m.Evidence(finding_id=unread.id, read_state="unread",
                         source_url="https://register.example/detail?id=1",
                         quote="Company number 12345678"))
        s.add(m.Verification(company_run_id=cr.id, verbatim=8, paraphrase=1,
                             not_found=1, no_quote=0, unreachable=3, accuracy=0.9,
                             duration_s=12.0,
                             checks=[{"field": "contact_email",
                                      "verdict": "not_found", "ratio": 0.4,
                                      "url": "https://example.co/contact",
                                      "quote": "hello@example.co"},
                                     {"field": "registration_number",
                                      "verdict": "unreachable", "ratio": 0.0,
                                      "url": "https://register.example/detail?id=1",
                                      "quote": "Company number 12345678"}]))
        s.add(m.Qualification(company_run_id=cr.id, score=72.0, tier="strong",
                              rationale="UK mobility operator.",
                              icp_match={"matched": ["sector"], "missed": []}))
        s.add(m.Step(company_run_id=cr.id, seq=1, type="tool_result",
                     tool_name="open_page", tool_input={"url": "https://example.co/"},
                     url="https://example.co/", duration_ms=120))
        s.add(m.Step(company_run_id=cr.id, seq=2, type="tool_result",
                     tool_name="open_page",
                     tool_input={"url": "https://example.co/app", "escalated": True,
                                 "reason": "only 300 characters of text"},
                     duration_ms=1900))
        # A second run, still going, so the live view has something to show. The
        # finished run above cannot exercise it: the panel that explains the Chrome
        # window only exists while there is a window to explain.
        live_run = m.Run(label="in flight", model="claude-haiku-5-5", effort="medium",
                         engine="browser", status=m.Status.RUNNING.value,
                         objectives="who runs it")
        s.add(live_run)
        s.flush()
        live_cr = m.CompanyRun(run_id=live_run.id, company_id=company.id,
                               status=m.Status.RUNNING.value)
        s.add(live_cr)
        s.flush()
        live_branch = m.Branch(company_run_id=live_cr.id, name="people", depth=1,
                               status=m.Status.RUNNING.value, question="Who runs it?")
        s.add(live_branch)
        s.flush()
        s.add(m.Step(company_run_id=live_cr.id, seq=1, type="tool_result",
                     branch_id=live_branch.id, tool_name="open_page",
                     url="https://example.co/team",
                     tool_input={"url": "https://example.co/team", "escalated": True,
                                 "browser_launched": True,
                                 "reason": "the page renders itself with JavaScript"},
                     # A rendered page means there is something to watch. The file
                     # itself is never fetched here: the picture only loads once
                     # somebody asks for it, which is the behaviour under test.
                     screenshot_path=str(tmp / "shot.png"),
                     duration_ms=2100))
        # One already archived, so the archive view has something to select and the
        # delete question can be reached by a test.
        from datetime import datetime, timezone

        done_and_filed = m.Run(label="last month", model="claude-haiku-5-5",
                               effort="medium", engine="browser",
                               status=m.Status.DONE.value,
                               archived_at=datetime.now(timezone.utc))
        s.add(done_and_filed)
        s.flush()
        s.add(m.CompanyRun(run_id=done_and_filed.id, company_id=company.id,
                           status=m.Status.DONE.value, cost_usd=0.02))
        ids = (run.id, cr.id)
        live_id = live_run.id

    port = _free_port()
    config = uvicorn.Config(create_app(settings), host="127.0.0.1", port=port,
                            log_level="error")
    uv_server = uvicorn.Server(config)
    thread = threading.Thread(target=uv_server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if uv_server.started:
            break
        threading.Event().wait(0.05)
    yield f"http://127.0.0.1:{port}", ids, live_id
    uv_server.should_exit = True
    thread.join(timeout=5)
    if previous is not None:
        os.environ["ANTHROPIC_API_KEY"] = previous
    reset_engine()


@pytest.fixture(scope="module")
def page(server):
    from playwright.sync_api import sync_playwright

    base, ids, live_id = server
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        pg = browser.new_page(viewport={"width": 1280, "height": 900})
        problems: list[str] = []
        pg.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
        pg.on("console", lambda msg: problems.append(f"console: {msg.text}")
              if msg.type == "error" else None)
        pg.problems = problems
        pg.base = base
        pg.ids = ids
        pg.live_id = live_id
        yield pg
        browser.close()


def _visit(page, path):
    page.goto(f"{page.base}/#{path}")
    page.wait_for_timeout(700)
    assert not page.problems, page.problems


def test_the_run_list_renders(page):
    _visit(page, "/")
    body = page.inner_text("#view")
    assert "demo" in body
    assert "who runs it" in body


def test_a_run_lists_its_companies(page):
    _, (run_id, _) = page.base, page.ids
    _visit(page, f"/runs/{run_id}")
    body = page.inner_text("#view")
    assert "example.co" in body
    assert "UK mobility" in body, "the ideal customer should be shown"


def test_the_company_is_titled_by_name_not_domain(page):
    """A domain is how you reached a company, not what it is called."""
    _, cr_id = page.ids
    _visit(page, f"/companies/{cr_id}")
    assert page.inner_text("h1").strip() == "Example Co"
    assert "example.co" in page.inner_text(".page-head")


def test_the_profile_shows_fixed_columns_and_the_verdict(page):
    _, cr_id = page.ids
    _visit(page, f"/companies/{cr_id}")
    body = page.inner_text("#view")
    assert "legal_name" in body and "EXAMPLE HOLDINGS LTD." in body
    assert "contact_email" in body, "contact details belong in the profile"
    assert "not established" in body, "an empty core column must say so"
    # The tier is upper-cased by the stylesheet, so compare case-insensitively.
    assert "strong" in body.lower() and "72" in body
    # A finding outside the vocabulary is shown, not dropped.
    assert "board_page_date" in body


def test_the_tabs_switch_without_reloading(page):
    _, cr_id = page.ids
    _visit(page, f"/companies/{cr_id}")
    page.click("button[data-tab=people]")
    page.wait_for_timeout(300)
    assert "Jordan Blake" in page.inner_text("#panel")
    page.click("button[data-tab=evidence]")
    page.wait_for_timeout(300)
    assert "a sentence from the page" in page.inner_text("#panel")
    page.click("button[data-tab=trace]")
    page.wait_for_timeout(600)
    trace = page.inner_text("#panel")
    assert "needed a real browser" in trace
    assert "only 300 characters" in trace
    assert not page.problems, page.problems


def test_the_form_cannot_be_started_without_a_key(page):
    """Nothing that costs money should be one click away when it cannot work."""
    _visit(page, "/new")
    # The submit button specifically. The form also carries a plain "fill in an
    # example" button, which must stay usable with no key -- it spends nothing.
    assert page.get_attribute('#run-form button[type="submit"]', "disabled") is not None
    assert page.get_attribute("#icp-example", "disabled") is None
    assert "ANTHROPIC_API_KEY" in page.inner_text("#view")


def test_the_new_run_form_refuses_bad_json_before_spending(page):
    _visit(page, "/new")
    page.fill("#domains", "example.com")
    page.fill("#objectives", "who runs it")
    page.fill("#icp", "{not json")
    # Submitted rather than clicked: the validation has to hold whatever state the
    # Start button is in.
    page.dispatch_event("#run-form", "submit")
    page.wait_for_timeout(300)
    assert "valid JSON" in page.inner_text("#form-error")


def test_an_unknown_page_does_not_break_the_shell(page):
    _visit(page, "/nowhere")
    assert "No such page" in page.inner_text("#view")
    assert page.inner_text(".wordmark").strip().startswith("Scout")


def test_a_row_can_be_followed_from_the_keyboard(page):
    """The whole row is the target, so it has to behave like a link without a mouse.

    The runs list is the exception and does so with a real link, because a row that is
    itself a link cannot hold a checkbox without the two fighting over the click.
    """
    _visit(page, f"/runs/{page.ids[0]}")
    page.focus(".row-link")
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    assert "/companies/" in page.url
    assert not page.problems, page.problems


def test_a_run_can_be_opened_from_the_list_without_a_mouse(page):
    _visit(page, "/")
    page.focus('tbody a[href^="#/runs/"]')
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    assert "/runs/" in page.url
    assert not page.problems, page.problems


def test_the_tabs_are_announced_as_tabs(page):
    _, cr_id = page.ids
    _visit(page, f"/companies/{cr_id}")
    assert page.get_attribute("#tabs", "role") == "tablist"
    assert page.get_attribute("button[data-tab=profile]", "aria-selected") == "true"
    assert page.get_attribute("button[data-tab=people]", "aria-selected") == "false"


def test_it_reads_on_a_phone(page):
    """One column, no horizontal scrolling, nothing clipped."""
    _, cr_id = page.ids
    page.set_viewport_size({"width": 390, "height": 844})
    try:
        _visit(page, f"/companies/{cr_id}")
        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth"
        )
        if overflow > 1:
            # Name what is sticking out, so the failure is actionable.
            wide = page.evaluate("""() => {
              const w = window.innerWidth;
              return [...document.querySelectorAll('*')]
                .filter((el) => el.getBoundingClientRect().right > w + 1)
                .map((el) => `${el.tagName}.${el.className} "${
                  (el.textContent || '').trim().slice(0, 40)}"`)
                .slice(0, 6);
            }""")
            raise AssertionError(f"{overflow}px of horizontal scroll: {wide}")
        assert "EXAMPLE HOLDINGS LTD." in page.inner_text("#view")
    finally:
        page.set_viewport_size({"width": 1280, "height": 900})


def test_a_caveat_in_the_name_does_not_become_the_heading(page):
    """A recorded value often carries a parenthetical note. It belongs in the row,
    not in the heading, where it pushes the name off the line."""
    _, cr_id = page.ids
    _visit(page, f"/companies/{cr_id}")
    assert page.inner_text("h1").strip() == "Example Co"
    # The full value, caveat included, is still shown where it belongs.
    assert "site header reads EXAMPLE.CO" in page.inner_text("#panel")


@pytest.mark.parametrize("width", [390, 1024, 1280, 1440, 1728])
def test_the_column_is_centred_at_every_width(page, width):
    """A max-width with no auto margin pins the column to the left and dumps the
    whole surplus on the right. At 1728px that was 612px of nothing on one side and
    a 36px gutter on the other, which is what it looked like."""
    _, cr_id = page.ids
    page.set_viewport_size({"width": width, "height": 900})
    try:
        _visit(page, f"/companies/{cr_id}")
        gaps = page.evaluate(
            """() => {
              const right = [...document.querySelectorAll('.profile-aside')]
                .map((e) => e.getBoundingClientRect().right);
              const left = [...document.querySelectorAll('.profile-field')]
                .map((e) => e.getBoundingClientRect().left);
              return {
                left: Math.round(Math.min(...left)),
                right: Math.round(window.innerWidth - Math.max(...right)),
                wordmark: Math.round(
                  document.querySelector('.wordmark').getBoundingClientRect().left),
                overflow: Math.round(
                  document.documentElement.scrollWidth - window.innerWidth),
              };
            }"""
        )
        assert abs(gaps["left"] - gaps["right"]) <= 2, gaps
        assert gaps["left"] >= 16, f"gutter too tight: {gaps}"
        # The masthead shares the column, so the wordmark sits over the first field.
        assert abs(gaps["wordmark"] - gaps["left"]) <= 2, gaps
        assert gaps["overflow"] <= 1, gaps
    finally:
        page.set_viewport_size({"width": 1280, "height": 900})


# ----------------------------------------------------------- what it is doing


def test_a_live_run_says_what_it_is_doing_right_now(page):
    """The run page used to show a table of totals while the agent worked in silence."""
    _visit(page, f"/runs/{page.live_id}")
    panel = page.locator(".activity")
    assert panel.count() == 1
    text = panel.inner_text()
    assert "Chrome window" in text
    assert "example.co" in text
    assert "researching people" in text


def test_the_browser_is_explained_and_does_not_take_the_screen(page):
    """The confusing part was never the waiting, it was an unexplained browser.

    This used to promise that a window appearing was Scout. The window does not
    appear any more, so the note says what it uses and, on a live run, points at the
    line that shows which page it is on.
    """
    _visit(page, f"/runs/{page.live_id}")
    note = page.locator(".browser-note").inner_text()
    assert "headless browser" in note
    assert "which page it is on" in note


def test_the_live_panel_marks_the_browser_step_differently(page):
    """Eleven kinds of step, one of them visible on the operator's own screen."""
    _visit(page, f"/runs/{page.live_id}")
    assert page.locator('.activity[data-kind="browser"]').count() == 1


def test_a_finished_run_does_not_explain_a_window_that_will_not_open(page):
    _visit(page, f"/runs/{page.ids[0]}")
    assert page.locator(".activity").count() == 0
    assert page.locator(".browser-note").count() == 0


def test_one_company_is_not_narrated_twice_on_the_same_screen(page):
    """The panel above the table already says it. Repeating it in the row reads as
    two things happening rather than one."""
    _visit(page, f"/runs/{page.live_id}")
    assert page.locator(".row-activity").count() == 0


def test_the_trace_reads_as_sentences_rather_than_tool_names(page):
    _visit(page, f"/companies/{page.ids[1]}?t=trace")
    said = page.locator(".trace-said").first.inner_text()
    assert "Read" in said and "example.co" in said
    # The measurement is still there, underneath, for anyone who doubts the sentence.
    assert page.locator(".trace-detail .escalated").count() >= 1


def test_the_new_run_form_warns_about_the_browser_before_you_start(page):
    _visit(page, "/new")
    assert "headless browser" in page.locator(".browser-note").inner_text()


# --------------------------------------------------------------- the archive


def test_nothing_is_offered_until_a_run_is_picked(page):
    """A standing delete button beside work that cost money is a trap."""
    _visit(page, "/")
    assert page.locator("#actions").count() == 0


def test_picking_a_run_offers_the_archive_and_not_a_delete(page):
    """Deleting is not reachable from this screen at all."""
    _visit(page, "/")
    page.locator("[data-pick]").first.check()
    page.wait_for_timeout(300)
    bar = page.locator("#actions")
    # Upper-cased by the stylesheet, so compare without case.
    assert "archive" in bar.inner_text().lower()
    assert bar.locator('[data-act="delete"]').count() == 0
    assert not page.problems, page.problems


def test_a_partial_selection_is_shown_as_partial(page):
    """Unchecked would invite a click that clears the selection rather than finishing it."""
    _visit(page, "/")
    page.locator("[data-pick]").first.check()
    page.wait_for_timeout(300)
    if page.locator("[data-pick]").count() > 1:
        assert page.evaluate("() => document.querySelector('#pick-all').indeterminate")


def test_the_archive_says_that_nothing_has_been_thrown_away(page):
    _visit(page, "/archive")
    text = page.inner_text("#view").lower()
    assert "kept in full" in text
    assert "put one back" in text
    assert not page.problems, page.problems


def test_the_footer_says_what_the_database_path_is(page):
    """The path on its own meant nothing to anyone who had not built this."""
    _visit(page, "/")
    footer = page.inner_text(".colophon")
    assert "stored in this one file" in footer
    assert "scout.db" in footer


def test_the_headline_stats_explain_coverage_and_drop_corroboration(page):
    """Corroborated was read as a score out of everything, and it is not one.

    It counts facts published in two places, which for a small private company is
    almost none: one real run showed 2 of 46 while all 44 others had a page behind
    them. It still badges the rows it applies to and still finds the conflicts. What
    is left on the headline needs saying plainly, because "core coverage" does not
    tell you it means nine named columns.
    """
    _, cr_id = page.ids
    _visit(page, f"/companies/{cr_id}")
    # The labels are uppercased by the stylesheet, so compare without case.
    stats = page.inner_text(".stats").lower()
    assert "core coverage" in stats
    assert "corroborated" not in stats

    dot = page.locator(".stats .hint-dot")
    bubble = page.locator(".stats .hint-bubble")
    assert dot.count() == 1

    # text_content, not inner_text: the bubble starts hidden and inner_text is empty
    # for anything not rendered.
    assert "basic company profile" in bubble.text_content()

    # The browser's own tooltip showed nothing on this page, so what matters is that
    # the written one actually appears, not that the markup is present.
    assert not bubble.is_visible()
    dot.hover()
    page.wait_for_timeout(250)
    assert bubble.is_visible(), "hovering the dot must show the explanation"

    # And without a mouse.
    page.reload()
    page.locator(".stats .hint-dot").focus()
    page.wait_for_timeout(250)
    assert page.locator(".stats .hint-bubble").is_visible()


def test_the_footer_links_to_the_source(page):
    """Open source is the main thing Scout has over the hosted tools, and a reader
    who cannot find the code has to take that on trust."""
    _visit(page, "/")
    link = page.locator('.colophon-aside a[href*="github.com"]')
    assert link.count() == 1
    assert "github.com/Ayzora/scout" in link.get_attribute("href")


def test_resetting_the_totals_asks_first_and_says_what_goes(page):
    """The counters are real row counts, so clearing them means deleting the runs.
    The question has to say that before it is answered, in the place it was asked."""
    _visit(page, "/")
    page.locator("#reset-totals").click()
    asked = page.inner_text("#colophon-reset")
    assert "cannot be undone" in asked
    assert "findings" in asked

    page.locator("#reset-no").click()
    assert page.locator("#reset-totals").count() == 1
    assert "runs" in page.inner_text("#masthead-meta")


def test_the_ideal_customer_field_shows_the_format_rather_than_describing_it(page):
    """The format used to be explained in a paragraph about brackets and commas,
    which is longer than the thing it explains. The example button fills in a valid
    one, so the hint only has to say what the field is for and what empty means."""
    _visit(page, "/new")
    text = page.inner_text("#view")
    assert "scored out of 100" in text
    assert "Leave it empty to get a description" in text
    page.locator("#icp-example").click()
    page.wait_for_timeout(200)
    import json
    assert json.loads(page.input_value("#icp"))["sector"]
    assert not page.problems, page.problems


def test_a_malformed_ideal_customer_says_what_to_look_for(page):
    _visit(page, "/new")
    page.fill("#icp", "{sector: UK construction}")
    # Submitted rather than clicked: with no key the Start button is disabled, and the
    # validation has to hold whatever state it is in.
    page.dispatch_event("#run-form", "submit")
    page.wait_for_timeout(300)
    assert "commas" in page.inner_text("#form-error")


# ------------------------------------------------------------- the contacts


def test_the_people_tab_leads_with_how_to_reach_the_business(page):
    """The demo question is "who do I write to", so the routes come first."""
    _visit(page, f"/companies/{page.ids[1]}?t=people")
    text = page.inner_text("#panel")
    # Section headings are upper-cased by the stylesheet.
    assert "how to reach the business" in text.lower()
    assert "hello@example.co" in text


def test_people_with_a_published_route_are_listed_first(page):
    _visit(page, f"/companies/{page.ids[1]}?t=people")
    names = page.locator("#panel tbody tr td:first-child").all_inner_texts()
    assert names.index("Sam Okonkwo") < names.index("Jordan Blake"), (
        "someone you can contact outranks a name you cannot"
    )


def test_a_contact_from_a_directory_is_kept_and_flagged(page):
    """Kept because a flagged number beats a blank; flagged because it is not a
    register saying it."""
    _visit(page, f"/companies/{page.ids[1]}?t=people")
    row = page.locator("#panel tbody tr", has_text="Sam Okonkwo")
    assert "0121 496 0011" in row.inner_text()
    assert row.locator(".flag-check").count() == 1
    assert "unverified" in row.locator(".flag-check").inner_text()


def test_a_person_from_the_company_itself_is_not_flagged_as_unverified(page):
    _visit(page, f"/companies/{page.ids[1]}?t=people")
    row = page.locator("#panel tbody tr", has_text="Jordan Blake")
    assert row.locator(".flag-check").count() == 0


def test_a_phone_number_can_be_dialled_and_an_address_written_to(page):
    _visit(page, f"/companies/{page.ids[1]}?t=people")
    assert page.locator('#panel a[href^="tel:"]').count() >= 1
    assert not page.problems, page.problems


def test_deleting_asks_in_the_bar_rather_than_in_a_browser_dialog(page):
    """A native confirm() cannot be styled, cannot be tested without a handler, and
    says "localhost says" to a client watching a demo."""
    _visit(page, "/archive")
    page.locator("[data-pick]").first.check()
    page.wait_for_timeout(300)
    page.locator('[data-act="delete"]').click()
    page.wait_for_timeout(300)
    bar = page.locator("#actions")
    assert "cannot be undone" in bar.inner_text()
    assert bar.locator('[data-act="delete-confirm"]').count() == 1


def test_the_delete_question_can_be_backed_out_of(page):
    _visit(page, "/")          # navigate, so the previous test's state is cleared
    _visit(page, "/archive")
    page.locator("[data-pick]").first.check()
    page.wait_for_timeout(300)
    page.locator('[data-act="delete"]').click()
    page.wait_for_timeout(300)
    page.locator('[data-act="cancel"]').click()
    page.wait_for_timeout(300)
    assert page.locator('[data-act="delete-confirm"]').count() == 0
    assert page.locator('[data-act="delete"]').count() == 1
    assert not page.problems, page.problems


def test_costs_are_shown_in_dollars(page):
    """Dollars is what the API bills in, what the database stores, and the unit an
    international reader does not have to convert."""
    _visit(page, "/")
    costs = page.locator("tbody .cell-cost").all_inner_texts()
    assert costs, "no cost column to check"
    assert all(c.startswith("$") or c == "\u2014" for c in costs), costs
    assert "\u00a3" not in page.inner_text("body")


def test_an_unknown_route_leaves_no_nav_item_highlighted(page):
    """A stale highlight outliving its page is how the Archive button looked broken:
    an older cached app.js had no /archive route, so the click fell through to this
    branch and the nav went on pointing at New run."""
    _visit(page, "/new")
    assert page.locator('[data-nav="new"][aria-current]').count() == 1
    _visit(page, "/nonsense")
    assert page.locator("[data-nav][aria-current]").count() == 0
    assert "No such page" in page.inner_text("#view")


def test_each_nav_item_highlights_when_it_is_the_page(page):
    for path, nav in [("/", "runs"), ("/new", "new"), ("/archive", "archive")]:
        _visit(page, path)
        current = page.locator("[data-nav][aria-current]")
        assert current.count() == 1, f"{path}: {current.all_inner_texts()}"
        assert current.first.get_attribute("data-nav") == nav


def test_an_armed_delete_does_not_follow_you_to_another_page(page):
    """Leaving the page is not an answer to the question."""
    _visit(page, "/")
    _visit(page, "/archive")
    page.locator("[data-pick]").first.check()
    page.wait_for_timeout(300)
    page.locator('[data-act="delete"]').click()
    page.wait_for_timeout(300)
    _visit(page, "/")
    _visit(page, "/archive")
    assert page.locator("#actions").count() == 0, "the selection went with it"
    assert not page.problems, page.problems


def test_what_to_collect_is_free_text_and_empty_by_default(page):
    """Asking someone to learn a field vocabulary to use a research tool is asking
    them not to use it. Empty means the contacts preset, so the box refines the run
    rather than being a thing you must fill in before you can start one."""
    _visit(page, "/new")
    box = page.locator("#fields")
    assert box.count() == 1
    assert box.evaluate("el => el.tagName") == "TEXTAREA"
    assert box.input_value() == ""


def test_the_form_still_works_out_the_country_unless_it_is_told(page):
    """Nobody researching a small business is thinking about its jurisdiction, so
    inference stays the default and the control is an override rather than a question.

    The dropdown itself was left out at first on that reasoning. What it missed is the
    case the reasoning does not cover: a .com company that is not American, where the
    domain says nothing and the operator already knows the answer.
    """
    _visit(page, "/new")
    assert page.locator("#country").input_value() == ""


# ------------------------------------------------- provenance, audit, exports


def test_a_citation_nobody_opened_is_flagged_where_it_is_read(page):
    """The whole point: it has to be visible on the row, not in a log.

    A blind test produced six statutory-register citations the agent had never
    opened, and every surface showed them as the soundest rows in the dossier.
    """
    _visit(page, f"/companies/{page.ids[1]}?t=evidence")
    assert page.locator(".flag-unread, .cite-unread").count() >= 1
    assert "never opened" in page.locator(".notice.bad").inner_text()


def test_the_audit_says_what_its_percentage_is_a_percentage_of(page):
    """100% of the pages that still load is not 100% of the sources, and a client
    reading the first as the second is the failure this panel exists to prevent."""
    _visit(page, f"/companies/{page.ids[1]}?t=evidence")
    audit = page.locator(".audit")
    assert "90" in audit.locator(".audit-score").inner_text()
    assert "could be re-checked" in audit.locator(".audit-head").inner_text()
    caveat = audit.locator(".audit-caveat").inner_text()
    assert "3 of 13 sources could not be re-read" in caveat


def test_the_audit_offers_to_run_itself_when_it_never_has(page):
    _visit(page, f"/companies/{page.ids[1]}?t=evidence")
    assert page.locator("#verify-now").count() == 1


def test_every_export_format_is_offered_and_actually_serves_a_file(page):
    _visit(page, f"/runs/{page.ids[0]}")
    links = page.locator(".export-link")
    assert links.count() == 4
    hrefs = [links.nth(i).get_attribute("href") for i in range(links.count())]
    assert {h.rsplit(".", 1)[1] for h in hrefs} == {"xlsx", "csv", "json", "md"}
    for href in hrefs:
        response = page.request.get(f"{page.base}{href}")
        assert response.status == 200, href
        assert len(response.body()) > 0


def test_a_person_with_a_published_profile_gets_a_link_to_it(page):
    """Manus beat Scout on exactly this: a name with no route is half a result."""
    _visit(page, f"/companies/{page.ids[1]}?t=people")
    row = page.locator("tr", has_text="Sam Okonkwo")
    assert row.locator('a[href="https://www.linkedin.com/in/sam"]').count() == 1


def test_the_browser_can_be_watched_without_a_window_appearing(page):
    """The window used to open over whatever the operator was doing. Now the page
    offers the view instead, and only when asked."""
    _visit(page, f"/runs/{page.live_id}")
    assert page.locator(".viewer-shot").count() == 0
    assert "Scout is reading a page in Chrome" in page.locator(".viewer-label").inner_text()


def test_a_long_company_name_with_an_aside_is_not_cut_mid_phrase(page):
    """"Example Co (site header reads EXAMPLE.CO)" is one name and one aside."""
    _visit(page, f"/companies/{page.ids[1]}")
    assert page.locator("h1").inner_text() == "Example Co"


def test_the_form_offers_the_registers_the_server_knows_about(page):
    """The country was wired through the API and the CLI and never reached the form,
    so the dashboard could only ever use the default."""
    _visit(page, "/new")
    page.wait_for_function(
        "() => document.querySelectorAll('#country option').length > 5"
    )
    options = page.locator("#country option")
    assert options.count() > 5
    assert "work it out from the domain" in options.nth(0).inner_text()
    assert "Companies House" in page.locator("#country option[value='GB']").inner_text()


def test_choosing_a_register_says_what_it_will_and_will_not_give_you(page):
    """Whether officers are published is the difference between naming the directors
    from a filing and taking them off an About page."""
    _visit(page, "/new")
    page.wait_for_function(
        "() => document.querySelector('#country option[value=GB]') !== null"
    )
    page.select_option("#country", "GB")
    assert "publishes its officers" in page.locator("#country-hint").inner_text()
    page.select_option("#country", "US")
    assert "does not publish officers" in page.locator("#country-hint").inner_text()


def test_every_source_link_leaves_the_dashboard(page):
    """A profile cell carries hosts, because hosts are what corroboration counts.
    They were put straight into an href, so clicking "example.com" asked the
    dashboard for /example.com and got its own 404 page."""
    for path in (f"/companies/{page.ids[0]}?t=profile",
                 f"/companies/{page.ids[0]}?t=people",
                 f"/companies/{page.ids[0]}?t=evidence"):
        _visit(page, path)
        hrefs = page.locator("a[target=_blank]").evaluate_all(
            "els => els.map(e => e.getAttribute('href'))"
        )
        assert hrefs, f"no outgoing links at all on {path}"
        for href in hrefs:
            assert href.startswith(("http://", "https://", "mailto:", "tel:")), (
                f"{href!r} on {path} is relative, so it points back at the dashboard"
            )


def test_a_source_link_opens_the_page_the_claim_came_from(page):
    """Not the site's front door: the page somebody has to read to check the claim."""
    _visit(page, f"/companies/{page.ids[0]}?t=profile")
    hrefs = page.locator(".profile .sources a").evaluate_all(
        "els => els.map(e => e.getAttribute('href'))"
    )
    assert any("/" in href.split("://", 1)[1] for href in hrefs), (
        "every source link is a bare domain, so the evidence page itself was lost"
    )


def _open_settings(page):
    """Open the settings sheet on a page that has no other sheet over it.

    These tests share one browser page and the router works on the hash, so a sheet
    left open by the test before is still over the masthead when the next one tries
    to click it -- which is a fact about the tests, not about the dashboard: a modal
    blocks the nav links that would navigate away from it.
    """
    page.evaluate("() => document.querySelectorAll('dialog').forEach(d => d.remove())")
    _visit(page, "/")
    page.wait_for_selector("#open-settings")
    page.click("#open-settings")
    page.wait_for_selector("dialog.sheet[open]")


def test_the_model_in_the_masthead_is_how_you_change_it(page):
    """The key and the model were environment variables, which is no use to anyone
    being handed the tool."""
    _open_settings(page)
    assert page.locator("#set-model option").count() >= 3
    assert page.locator("#set-key").count() == 1
    # The key field must not be a plain text box that shoulder-surfs.
    assert page.locator("#set-key").get_attribute("type") == "password"


def test_a_dearer_model_says_so_before_it_is_chosen(page):
    _open_settings(page)
    page.select_option("#set-model", "claude-opus-5-5")
    hint = page.locator("#model-hint").inner_text()
    assert "×" in hint and "cost" in hint.lower(), (
        f"choosing a model forty times the price said only: {hint!r}"
    )


def test_the_key_itself_is_never_put_on_the_page(page):
    """Only the last four characters, so you can tell which key is in use."""
    _open_settings(page)
    assert page.locator("#set-key").input_value() == "", (
        "the key was pre-filled into the form, so it is in the page source"
    )


def test_an_edited_stylesheet_reaches_the_browser(page):
    """The asset URLs were stamped with the release version, which changes a few
    times a year while these files change many times a day. The URL never moved, so
    Chrome kept answering it from its own cache: restarting the server showed the old
    page, and every edit looked as though it had not worked."""
    import re

    html = page.request.get(f"{page.base}/").text()
    stamps = re.findall(r"/assets/app\.(?:css|js)\?v=([^\"']+)", html)
    assert len(stamps) == 2, f"assets are not stamped at all: {stamps}"
    # Two different files cannot honestly carry the same fingerprint.
    assert stamps[0] != stamps[1], (
        f"both assets stamped {stamps[0]!r}, so the stamp is not about their contents"
    )
    from scout.api.app import VERSION

    assert VERSION not in stamps, (
        "the stamp is the release version again, so an edit will not reach anybody"
    )


def test_assets_are_revalidated_rather_than_guessed_at(page):
    """Without Cache-Control the browser invents its own expiry from the file date."""
    head = page.request.get(f"{page.base}/assets/app.css")
    assert "no-cache" in head.headers.get("cache-control", "")


def test_a_rows_figures_stay_together_instead_of_spreading_across_the_screen(page):
    """`table { width: 100% }` shares surplus width among every column in
    proportion, so a column holding "3" was given 145px and the status ended up
    189px from the cost it belongs beside. The text column takes the surplus now."""
    _visit(page, "/")
    page.wait_for_selector("tbody tr")
    gaps = page.evaluate("""() => {
      const row = document.querySelector('tbody tr');
      const cells = [...row.children];
      const ink = (td) => { const r = document.createRange();
        r.selectNodeContents(td); return r.getBoundingClientRect(); };
      // Every column but the first, which is the one meant to absorb the slack.
      const out = [];
      for (let i = 2; i < cells.length; i++) {
        out.push(Math.round(ink(cells[i]).left - ink(cells[i - 1]).right));
      }
      return out;
    }""")
    assert gaps, "the table has too few columns to tell"
    assert max(gaps) < 80, (
        f"columns are {max(gaps)}px apart at their widest: {gaps}. The surplus width "
        "is being shared out again instead of going to the text column."
    )


def test_every_value_sits_under_its_own_heading(page):
    """The figures were right-aligned, which lined them up with each other but not
    with the headings above them: "COMPANIES" began a hundred pixels before the
    "1/1" underneath it. A heading and its column read as one thing or as a
    mistake."""
    _visit(page, "/")
    page.wait_for_selector("tbody tr")
    off = page.evaluate("""() => {
      const ink = (el) => { const r = document.createRange();
        r.selectNodeContents(el); return r.getBoundingClientRect(); };
      const th = [...document.querySelectorAll('thead th')];
      const td = [...document.querySelector('tbody tr').children];
      return th.map((h, i) => {
        if (!td[i]) return null;
        const name = h.innerText.trim() || '\u00b7';
        // The status column is centred, because its values are words of different
        // lengths rather than figures; every other column shares a left edge.
        const centred = getComputedStyle(td[i]).textAlign === 'center';
        const a = ink(h), c = ink(td[i]);
        const d = centred
          ? ((c.left + c.right) / 2) - ((a.left + a.right) / 2)
          : c.left - a.left;
        return [name, Math.round(d)];
      }).filter(Boolean);
    }""")
    strays = [(name, d) for name, d in off if abs(d) > 1]
    assert not strays, f"these values do not sit under their heading: {strays}"
