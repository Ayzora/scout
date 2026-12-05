"""Archiving, restoring and deleting runs.

Clearing a run away is deliberately two decisions. A run costs real money to produce
and the findings are what the money bought, so getting one off the screen must not
mean destroying it: archiving is free and reversible, deleting is neither and is
reachable only from the archive. These tests pin that the second step cannot be
skipped, including by a caller going straight to the API.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from scout.api.app import create_app
from scout.api import queries
from scout.config import load_settings
from scout.db import models as m
from scout.db.runs import archive_runs, delete_runs, reset_runs, restore_runs
from scout.db.session import init_db, reset_engine, session_scope


@pytest.fixture
def db(tmp_path):
    settings = replace(load_settings(), data_dir=tmp_path)
    reset_engine()
    init_db(settings)
    yield settings
    reset_engine()


def _run(settings, *, status=m.Status.DONE.value, domain="example.co", steps=2):
    """A finished run with something underneath it worth not losing by accident."""
    with session_scope(settings) as s:
        company = m.Company(domain=domain)
        run = m.Run(label="batch", model="claude-haiku-5-5", effort="medium",
                    engine="browser", status=status)
        s.add_all([company, run])
        s.flush()
        cr = m.CompanyRun(run_id=run.id, company_id=company.id, status=status,
                          cost_usd=0.03)
        s.add(cr)
        s.flush()
        branch = m.Branch(company_run_id=cr.id, name="identity", depth=1,
                          status=status)
        s.add(branch)
        s.flush()
        finding = m.Finding(company_run_id=cr.id, field="legal_name",
                            value='"EXAMPLE LTD"', kind="fact", branch_id=branch.id)
        s.add(finding)
        s.flush()
        s.add(m.Evidence(finding_id=finding.id, source_url="https://example.co/",
                         quote="Example Ltd"))
        s.add(m.Review(finding_id=finding.id, verdict="approved"))
        person = m.Person(company_run_id=cr.id, name="Jordan Blake", kind="fact")
        s.add(person)
        s.flush()
        s.add(m.Evidence(person_id=person.id, source_url="https://example.co/team",
                         quote="Jordan Blake"))
        for i in range(steps):
            s.add(m.Step(company_run_id=cr.id, seq=i + 1, type="tool_result",
                         tool_name="open_page", branch_id=branch.id))
        return run.id


def _counts(settings):
    with session_scope(settings) as s:
        return {
            "runs": s.query(m.Run).count(),
            "companies": s.query(m.Company).count(),
            "company_runs": s.query(m.CompanyRun).count(),
            "findings": s.query(m.Finding).count(),
            "evidence": s.query(m.Evidence).count(),
            "people": s.query(m.Person).count(),
            "steps": s.query(m.Step).count(),
            "branches": s.query(m.Branch).count(),
            "reviews": s.query(m.Review).count(),
        }


# ------------------------------------------------------------------ archiving


def test_archiving_hides_a_run_from_the_list_and_keeps_every_row(db):
    run_id = _run(db)
    before = _counts(db)

    assert archive_runs(db, [run_id]).runs == [run_id]

    assert [r["id"] for r in queries.list_runs(db)] == []
    assert [r["id"] for r in queries.list_runs(db, archived=True)] == [run_id]
    assert _counts(db) == before, "archiving must not remove anything"


def test_an_archived_run_is_still_readable_in_full(db):
    """The point of archiving over deleting: the findings are still there."""
    run_id = _run(db)
    archive_runs(db, [run_id])
    detail = queries.get_run(db, run_id)
    assert detail is not None
    assert detail["companies"][0]["facts"] == 1


def test_restoring_puts_it_back(db):
    run_id = _run(db)
    archive_runs(db, [run_id])
    assert restore_runs(db, [run_id]).runs == [run_id]
    assert [r["id"] for r in queries.list_runs(db)] == [run_id]
    assert queries.list_runs(db, archived=True) == []


def test_archiving_twice_is_not_an_error_and_does_not_move_the_date(db):
    run_id = _run(db)
    archive_runs(db, [run_id])
    first = queries.list_runs(db, archived=True)[0]["archived_at"]
    archive_runs(db, [run_id])
    assert queries.list_runs(db, archived=True)[0]["archived_at"] == first


def test_a_working_run_cannot_be_archived_out_from_under_itself(db):
    run_id = _run(db, status=m.Status.RUNNING.value)
    result = archive_runs(db, [run_id])
    assert result.runs == []
    assert "working" in result.refused[run_id]


# ------------------------------------------------------------------- deleting


def test_deleting_is_refused_until_the_run_has_been_archived(db):
    """The archive is the second decision, and it is enforced here rather than by
    which button the interface happens to show."""
    run_id = _run(db)
    result = delete_runs(db, [run_id])
    assert result.runs == []
    assert "not archived" in result.refused[run_id]
    assert _counts(db)["findings"] == 1


def test_deleting_an_archived_run_takes_the_whole_tree_with_it(db):
    run_id = _run(db)
    archive_runs(db, [run_id])

    result = delete_runs(db, [run_id])

    assert result.runs == [run_id]
    assert result.findings == 1 and result.people == 1 and result.steps == 2
    assert _counts(db) == {
        "runs": 0, "company_runs": 0, "findings": 0, "evidence": 0,
        "people": 0, "steps": 0, "branches": 0, "reviews": 0,
        # The company is deliberately left: it is keyed by domain and reused by later
        # runs, so deleting one run must not take the identity other runs point at.
        # A reset is the operation that clears these up.
        "companies": 1,
    }


def test_deleting_one_run_leaves_the_others_alone(db):
    keep = _run(db, domain="keep.example")
    go = _run(db, domain="go.example")
    archive_runs(db, [go])

    delete_runs(db, [go])

    assert [r["id"] for r in queries.list_runs(db)] == [keep]
    assert _counts(db)["findings"] == 1


def test_the_screenshots_go_with_the_run(db):
    run_id = _run(db)
    archive_runs(db, [run_id])
    shots = db.screenshot_dir / f"run-{run_id}"
    shots.mkdir(parents=True, exist_ok=True)
    (shots / "0001.png").write_bytes(b"not really a png")
    other = db.screenshot_dir / f"run-{run_id + 99}"
    other.mkdir(parents=True, exist_ok=True)
    (other / "0001.png").write_bytes(b"someone else's")

    result = delete_runs(db, [run_id])

    assert result.screenshot_dirs == 1
    assert not shots.exists()
    assert other.exists(), "only this run's pictures"


def test_a_run_that_is_not_there_is_reported_rather_than_ignored(db):
    result = delete_runs(db, [9999])
    assert result.missing == [9999] and result.runs == []


def test_the_command_line_can_delete_without_archiving_first(db):
    """Naming a run id at a terminal is itself the deliberate act the archive
    provides in the interface, so the flag exists -- and must be explicit."""
    run_id = _run(db)
    assert delete_runs(db, [run_id], only_archived=False).runs == [run_id]
    assert _counts(db)["runs"] == 0


# ----------------------------------------------------------------- the API


def test_the_api_refuses_to_delete_a_run_that_was_never_archived(db):
    run_id = _run(db)
    with TestClient(create_app(db)) as client:
        response = client.post("/api/runs/delete", json={"run_ids": [run_id]})
    assert response.status_code == 409
    assert "not archived" in response.json()["detail"]
    assert _counts(db)["runs"] == 1


def test_the_api_archives_restores_and_then_deletes(db):
    run_id = _run(db)
    with TestClient(create_app(db)) as client:
        assert client.post("/api/runs/archive",
                           json={"run_ids": [run_id]}).status_code == 200
        assert client.get("/api/runs").json() == []
        assert len(client.get("/api/runs?archived=true").json()) == 1

        assert client.post("/api/runs/restore",
                           json={"run_ids": [run_id]}).status_code == 200
        assert len(client.get("/api/runs").json()) == 1

        client.post("/api/runs/archive", json={"run_ids": [run_id]})
        body = client.post("/api/runs/delete", json={"run_ids": [run_id]}).json()
    assert body["deleted"] == [run_id]
    assert _counts(db)["runs"] == 0


def test_the_api_says_which_run_does_not_exist(db):
    with TestClient(create_app(db)) as client:
        response = client.post("/api/runs/delete", json={"run_ids": [4242]})
    assert response.status_code == 404
    assert "4242" in response.json()["detail"]


def test_an_empty_selection_is_a_bad_request_rather_than_a_silent_success(db):
    with TestClient(create_app(db)) as client:
        assert client.post("/api/runs/delete", json={"run_ids": []}).status_code == 400


# ------------------------------------------------------------ resetting the totals

def test_a_reset_clears_every_run_archived_or_not(db):
    """The point of the button is the counters, and archiving first to get at it
    would defeat it: picking every run by hand is the chore being removed."""
    kept_out_of_the_archive = _run(db, domain="one.example")
    archived = _run(db, domain="two.example")
    archive_runs(db, [archived])

    out = reset_runs(db)

    assert sorted(out.deleted if hasattr(out, "deleted") else out.runs) == sorted(
        [kept_out_of_the_archive, archived]
    )
    assert _counts(db)["runs"] == 0


def test_a_reset_takes_the_companies_with_it(db):
    """Companies outlive the runs that found them, so cascading from runs alone
    leaves the identities standing and the company count unchanged after a reset
    that said it cleared everything."""
    _run(db, domain="one.example")
    assert _counts(db)["companies"] == 1

    out = reset_runs(db)

    assert out.companies == 1
    assert _counts(db)["companies"] == 0


def test_a_reset_will_not_touch_a_run_that_is_still_going(db):
    """Deleting the rows a worker is still writing to would leave it inserting
    children of a parent that has gone."""
    going = _run(db, status=m.Status.RUNNING.value, domain="busy.example")

    out = reset_runs(db)

    assert going in out.refused
    assert _counts(db)["runs"] == 1


def test_the_reset_endpoint_reports_the_totals_it_leaves_behind(db):
    run_id = _run(db)
    with TestClient(create_app(db)) as client:
        body = client.post("/api/totals/reset").json()
        assert client.get("/api/runs").json() == []
    assert body["deleted"] == [run_id]
    assert body["totals"]["runs"] == 0
    assert body["totals"]["findings"] == 0
    assert body["totals"]["spend_usd"] == 0
