"""The two things a client-facing dossier is judged on: whether a citation can be
opened, and whether the answer can leave the tool.

Written against the run that prompted them. A blind test on a Florida company
produced six statutory-register citations the agent had never opened -- the register
refused it, and it took the facts from a search result -- and the dossier displayed
them as the soundest rows on the page. Everything in the first half of this file
exists so that cannot happen silently again.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from scout.agent.recorder import Duplicate, Recorder
from scout.agent.sources import READ_OPENED, READ_SAME_HOST, READ_UNREAD
from scout.config import load_settings
from scout.db import models as m
from scout.db.session import init_db, reset_engine, session_scope


@pytest.fixture
def recorder(tmp_path):
    settings = replace(load_settings(), data_dir=tmp_path, headed=False)
    reset_engine()
    init_db(settings)
    with session_scope(settings) as s:
        company = m.Company(domain="northwind.example", name="Northwind")
        run = m.Run(model="test", effort="high")
        s.add_all([company, run])
        s.flush()
        cr = m.CompanyRun(run_id=run.id, company_id=company.id)
        s.add(cr)
        s.flush()
        cr_id = cr.id
    return Recorder(
        settings=settings,
        company_run_id=cr_id,
        company_domain="northwind.example",
    )


def _states(settings) -> list[str | None]:
    with session_scope(settings) as s:
        return [e.read_state for e in s.query(m.Evidence).all()]


# ------------------------------------------------------------- read states


def test_a_page_that_was_opened_is_recorded_as_read(recorder):
    recorder.fetched_urls.add("https://northwind.example/about")
    _, warning = recorder.record_finding(
        field_name="industry",
        value="Sensors",
        kind="fact",
        evidence_url="https://northwind.example/about",
        evidence_quote="We make sensors",
    )
    assert warning is None
    assert _states(recorder.settings) == [READ_OPENED]


def test_a_citation_to_an_unvisited_site_is_recorded_as_unread(recorder):
    _, warning = recorder.record_finding(
        field_name="industry",
        value="Sensors",
        kind="fact",
        evidence_url="https://directory.example/northwind",
        evidence_quote="A sensors company",
    )
    assert warning is not None
    assert _states(recorder.settings) == [READ_UNREAD]


def test_a_sibling_page_on_a_visited_host_is_recorded_as_unread(recorder):
    """The state that produced the bad rows: plausible, and not read."""
    recorder.visited_urls.add("https://register.example/search?q=northwind")
    _, warning = recorder.record_finding(
        field_name="legal_name",
        value="NORTHWIND SENSORS LLC",
        kind="fact",
        evidence_url="https://register.example/detail?id=123",
        evidence_quote="NORTHWIND SENSORS LLC",
    )
    assert "was not opened" in warning
    assert _states(recorder.settings) == [READ_SAME_HOST]


def test_a_host_that_refused_the_session_cannot_be_cited_as_read(recorder):
    """A register behind a bot wall is the case this is really about."""
    recorder.blocked_hosts.add("register.example")
    _, warning = recorder.record_finding(
        field_name="registration_number",
        value="L15000018743",
        kind="fact",
        evidence_url="https://register.example/detail?id=123",
        evidence_quote="Document Number L15000018743",
    )
    assert "refused this session" in warning
    assert _states(recorder.settings) == [READ_UNREAD]


def test_reading_the_page_afterwards_upgrades_the_citation(recorder):
    """Being told and then going to read it is the correction working."""
    recorder.record_finding(
        field_name="industry",
        value="Sensors",
        kind="fact",
        evidence_url="https://northwind.example/about",
        evidence_quote="We make sensors",
    )
    assert _states(recorder.settings) == [READ_UNREAD]

    recorder.fetched_urls.add("https://northwind.example/about")
    _, warning = recorder.record_finding(
        field_name="industry",
        value="Sensors",
        kind="fact",
        evidence_url="https://northwind.example/about",
        evidence_quote="We make sensors",
    )
    assert "no longer recorded as unread" in warning
    assert _states(recorder.settings) == [READ_OPENED]


def test_an_unread_source_does_not_corroborate_a_read_one():
    """Two search snippets agree by construction. That is not corroboration."""
    from scout.agent.merge import merge_findings

    rows = [
        {
            "field": "legal_name",
            "value": "Northwind Sensors LLC",
            "kind": "fact",
            "source_url": "https://northwind.example/about",
            "read_state": READ_OPENED,
        },
        {
            "field": "legal_name",
            "value": "Northwind Sensors LLC",
            "kind": "fact",
            "source_url": "https://register.example/detail",
            "read_state": READ_UNREAD,
        },
    ]
    claim = merge_findings(rows, company_domain="northwind.example").claims[0]
    assert claim.source_count == 2
    assert not claim.corroborated

    rows[1]["read_state"] = READ_OPENED
    claim = merge_findings(rows, company_domain="northwind.example").claims[0]
    assert claim.corroborated


def test_rows_from_before_the_check_existed_are_not_called_unread():
    """A run that predates the column is not evidence of having failed it."""
    from scout.agent.merge import merge_findings

    rows = [
        {
            "field": "legal_name",
            "value": "Northwind Sensors LLC",
            "kind": "fact",
            "source_url": host,
            "read_state": None,
        }
        for host in (
            "https://northwind.example/about",
            "https://register.example/detail",
        )
    ]
    assert merge_findings(rows, company_domain="northwind.example").claims[0].corroborated


# -------------------------------------------------- one answer per question


def test_a_second_source_for_a_claim_joins_it_rather_than_repeating_it(recorder):
    """The dossier gets one row and two sources, not two rows."""
    recorder.fetched_urls.update(
        {"https://northwind.example/about", "https://news.example/story"}
    )
    first, _ = recorder.record_finding(
        field_name="industry",
        value="Sensors",
        kind="fact",
        evidence_url="https://northwind.example/about",
        evidence_quote="We make sensors",
    )
    second, note = recorder.record_finding(
        field_name="sector",  # a different name for the same column
        value="Sensors",
        kind="fact",
        evidence_url="https://news.example/story",
        evidence_quote="the sensors maker",
    )
    assert second == first
    assert "already held" in note
    with session_scope(recorder.settings) as s:
        assert s.query(m.Finding).count() == 1
        assert s.query(m.Evidence).count() == 2


def test_a_more_specific_value_gets_its_own_row(recorder):
    recorder.fetched_urls.add("https://northwind.example/about")
    recorder.record_finding(
        field_name="products_services",
        value="Punching",
        kind="fact",
        evidence_url="https://northwind.example/about",
        evidence_quote="Punching",
    )
    recorder.record_finding(
        field_name="products_services",
        value="Punching: CNC punching for clean holes in steel and aluminium",
        kind="fact",
        evidence_url="https://northwind.example/about",
        evidence_quote="CNC punching for clean holes",
    )
    with session_scope(recorder.settings) as s:
        assert s.query(m.Finding).count() == 2


def test_the_same_claim_from_the_same_page_twice_is_refused(recorder):
    recorder.fetched_urls.add("https://northwind.example/about")
    recorder.record_finding(
        field_name="industry",
        value="Sensors",
        kind="fact",
        evidence_url="https://northwind.example/about",
        evidence_quote="We make sensors",
    )
    with pytest.raises(Duplicate):
        recorder.record_finding(
            field_name="industry",
            value="Sensors",
            kind="fact",
            evidence_url="https://northwind.example/about",
            evidence_quote="We make sensors",
        )


def test_a_field_cannot_be_established_and_unknown_at_once(recorder):
    """A dossier that states a company number and also says it was not found is
    worse than either row on its own. A blind test produced exactly that."""
    recorder.fetched_urls.add("https://northwind.example/about")
    recorder.record_finding(
        field_name="registration_number",
        value="L15000018743",
        kind="fact",
        evidence_url="https://northwind.example/about",
        evidence_quote="Company number L15000018743",
    )
    with pytest.raises(Duplicate, match="already established"):
        recorder.mark_unknown(
            field_name="registration_number", reason="could not reach the register"
        )


def test_an_unknown_is_withdrawn_when_the_field_is_later_established(recorder):
    """Branches run in any order, so the unknown often lands first."""
    recorder.mark_unknown(
        field_name="formation date (state record)", reason="register refused us"
    )
    recorder.fetched_urls.add("https://northwind.example/about")
    _, note = recorder.record_finding(
        field_name="founded",
        value="30 January 2015",
        kind="fact",
        evidence_url="https://northwind.example/about",
        evidence_quote="Established in 2015",
    )
    assert "withdrawn" in note
    with session_scope(recorder.settings) as s:
        kinds = [f.kind for f in s.query(m.Finding).all()]
    assert kinds == ["fact"]


# ------------------------------------------------------------------ exports


@pytest.fixture
def exportable(recorder):
    """One finished company with a profile, a person and a conflict."""
    recorder.fetched_urls.update(
        {"https://northwind.example/about", "https://register.example/detail"}
    )
    recorder.record_finding(
        field_name="legal_name",
        value="NORTHWIND SENSORS LLC",
        kind="fact",
        evidence_url="https://register.example/detail",
        evidence_quote="NORTHWIND SENSORS LLC",
    )
    recorder.record_finding(
        field_name="contact_email",
        value="hello@northwind.example",
        kind="fact",
        evidence_url="https://northwind.example/about",
        evidence_quote="hello@northwind.example",
    )
    recorder.record_person(
        name="Ada Okafor",
        role="Managing Director",
        seniority="executive",
        contact={"email": "ada@northwind.example", "profile": "https://example.com/ada"},
        evidence_url="https://northwind.example/about",
        evidence_quote="Ada Okafor, Managing Director",
    )
    recorder.mark_unknown(field_name="revenue", reason="nothing published")
    with session_scope(recorder.settings) as s:
        run_id = s.query(m.Run).one().id
    return recorder.settings, run_id


@pytest.mark.parametrize("fmt", ["csv", "xlsx", "json", "md"])
def test_every_format_writes_a_file_with_the_findings_in_it(exportable, tmp_path, fmt):
    from scout.export import (
        export_run_csv,
        export_run_json,
        export_run_markdown,
        export_run_xlsx,
    )

    settings, run_id = exportable
    writer = {
        "csv": export_run_csv,
        "xlsx": export_run_xlsx,
        "json": export_run_json,
        "md": export_run_markdown,
    }[fmt]
    out = tmp_path / f"out.{fmt}"
    assert writer(settings, run_id, out) == 1
    assert out.stat().st_size > 0

    if fmt == "xlsx":
        import openpyxl

        wb = openpyxl.load_workbook(out)
        assert wb.sheetnames == [
            "Companies", "Profile", "People", "Evidence", "Not found",
            "About this run",
        ]
        # The header is frozen on every sheet, or a hundred rows cannot be read.
        assert all(wb[name].freeze_panes == "A2" for name in wb.sheetnames)
        people = [list(r) for r in wb["People"].iter_rows(min_row=2, values_only=True)]
        assert people[0][1] == "Ada Okafor"
        assert people[0][5] == "https://example.com/ada"
    else:
        text = out.read_text(encoding="utf-8")
        assert "NORTHWIND SENSORS LLC" in text
        if fmt != "csv":
            assert "Ada Okafor" in text


def test_the_markdown_dossier_flags_a_citation_nobody_opened(recorder, tmp_path):
    from scout.export import export_run_markdown

    recorder.record_finding(
        field_name="legal_name",
        value="NORTHWIND SENSORS LLC",
        kind="fact",
        evidence_url="https://register.example/detail",
        evidence_quote="NORTHWIND SENSORS LLC",
    )
    with session_scope(recorder.settings) as s:
        run_id = s.query(m.Run).one().id
    out = tmp_path / "dossier.md"
    export_run_markdown(recorder.settings, run_id, out)
    assert "page not opened" in out.read_text(encoding="utf-8")


def test_an_unknown_format_is_refused_rather_than_guessed(exportable):
    from fastapi.testclient import TestClient

    from scout.api.app import create_app

    settings, run_id = exportable
    client = TestClient(create_app(settings))
    assert client.get(f"/api/runs/{run_id}/export.docx").status_code == 404
    assert client.get(f"/api/runs/{run_id}/export.csv").status_code == 200
    assert client.get("/api/runs/4321/export.csv").status_code == 404


# ------------------------------------------------------- downloading a run


@pytest.fixture
def api_client(exportable):
    """The dashboard, over the same run the file exports are tested on."""
    from fastapi.testclient import TestClient

    from scout.api.app import create_app

    settings, run_id = exportable
    with TestClient(create_app(settings)) as client:
        client.run_id = run_id
        yield client


def test_a_download_is_named_after_the_run_not_after_the_url(api_client):
    """Chrome names a download from the URL's last segment unless the response says
    otherwise, so four different exports all arrived as "export.json"."""
    r = api_client.get(f"/api/runs/{api_client.run_id}/export.json")
    assert r.status_code == 200
    disposition = r.headers["content-disposition"]
    assert "attachment" in disposition
    assert ".json" in disposition
    assert "export.json" not in disposition


def test_asking_for_the_same_download_twice_works_twice(api_client):
    """It was built into a temporary directory and deleted once the response was
    sent, so a browser that asks again -- which Chrome does -- got nothing.

    The second file has to hold the same workbook, not the same bytes. An xlsx is a
    zip, every entry carries a timestamp, and zip timestamps are kept to the nearest
    two seconds: two builds either side of that boundary differ byte for byte while
    saying exactly the same thing. On Linux and macOS both landed inside one window
    and the stricter test passed for a year; on the slower Windows runner they did
    not, which is a fact about the clock rather than about the export.
    """
    first = api_client.get(f"/api/runs/{api_client.run_id}/export.xlsx")
    second = api_client.get(f"/api/runs/{api_client.run_id}/export.xlsx")
    assert first.status_code == second.status_code == 200
    assert len(first.content) > 0 and len(second.content) > 0

    from io import BytesIO

    import openpyxl

    books = [openpyxl.load_workbook(BytesIO(r.content)) for r in (first, second)]
    assert books[0].sheetnames == books[1].sheetnames
    for sheet in books[0].sheetnames:
        rows = [list(b[sheet].iter_rows(values_only=True)) for b in books]
        assert rows[0] == rows[1], f"{sheet} differs between the two downloads"


def test_an_unknown_format_says_which_ones_there_are(api_client):
    r = api_client.get(f"/api/runs/{api_client.run_id}/export.docx")
    assert r.status_code == 404
    assert "xlsx" in r.json()["detail"]


def test_the_dashboard_promises_the_number_of_sheets_it_delivers(exportable, tmp_path):
    """The card said five sheets and the file had six. A small lie about a file
    somebody is about to send a client is still a lie."""
    import re

    import openpyxl

    from scout.export import export_run_xlsx

    settings, run_id = exportable
    out = tmp_path / "book.xlsx"
    export_run_xlsx(settings, run_id, out)
    sheets = len(openpyxl.load_workbook(out).sheetnames)

    js = (
        Path("src/scout/api/static/assets/app.js").read_text(encoding="utf-8")
    )
    claimed = re.search(r"on (\w+) sheets", js)
    assert claimed, "the Excel card no longer says how many sheets there are"
    words = {"four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}
    assert words[claimed.group(1)] == sheets, (
        f"the card promises {claimed.group(1)} sheets and the file has {sheets}"
    )
