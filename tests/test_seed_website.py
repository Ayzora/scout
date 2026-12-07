"""Filling in the website from the run's own input."""

from __future__ import annotations

from dataclasses import replace

import pytest

from scout.agent.recorder import seed_website
from scout.agent.sources import READ_OPENED, READ_UNREAD
from scout.config import load_settings
from scout.db import models as m
from scout.db.session import init_db, reset_engine, session_scope


@pytest.fixture
def db(tmp_path):
    settings = replace(load_settings(), data_dir=tmp_path)
    reset_engine()
    init_db(settings)
    yield settings
    reset_engine()


def _company_run(settings, domain="example.co"):
    with session_scope(settings) as s:
        company = m.Company(domain=domain)
        run = m.Run(label="b", model="m", effort="medium", engine="browser",
                    status=m.Status.DONE.value)
        s.add_all([company, run])
        s.flush()
        cr = m.CompanyRun(run_id=run.id, company_id=company.id,
                          status=m.Status.DONE.value)
        s.add(cr)
        s.flush()
        return cr.id


def _finding(settings, company_run_id, field, value, url, read_state=READ_OPENED):
    with session_scope(settings) as s:
        f = m.Finding(company_run_id=company_run_id, field=field, value=value,
                      kind=m.FindingKind.FACT.value)
        s.add(f)
        s.flush()
        s.add(m.Evidence(finding_id=f.id, source_url=url, read_state=read_state,
                         quote="q"))
        return f.id


def _website(settings, company_run_id):
    with session_scope(settings) as s:
        return [
            (f.value, [(e.source_url, e.quote) for e in f.evidence])
            for f in s.query(m.Finding).filter(
                m.Finding.company_run_id == company_run_id,
                m.Finding.field == "website")
        ]


def test_the_website_is_filled_in_from_the_domain(db):
    """No page says "our website is example.co", so the quote rule leaves an agent
    nothing to write and the column came back empty with the answer in the input."""
    cr = _company_run(db)
    _finding(db, cr, "industry", "engineering", "https://example.co/about")

    assert seed_website(db, cr, "example.co") is not None

    (value, evidence), = _website(db, cr)
    assert value == "https://example.co"
    # The page Scout opened on that host is the proof the site resolves.
    assert evidence == [("https://example.co/about", None)]


def test_nothing_is_recorded_when_no_page_on_the_domain_was_opened(db):
    """Then the site is precisely what has not been established."""
    cr = _company_run(db)
    _finding(db, cr, "industry", "engineering",
             "https://find-and-update.company-information.service.gov.uk/x")

    assert seed_website(db, cr, "example.co") is None
    assert _website(db, cr) == []


def test_a_page_that_was_only_cited_is_not_proof(db):
    """A URL the agent wrote down without opening says nothing about the site."""
    cr = _company_run(db)
    _finding(db, cr, "industry", "e", "https://example.co/about",
             read_state=READ_UNREAD)

    assert seed_website(db, cr, "example.co") is None


def test_an_answer_from_an_agent_wins(db):
    """A redirect to the real site beats the domain that was typed."""
    cr = _company_run(db)
    _finding(db, cr, "website", "https://realsite.example",
             "https://example.co/about")

    assert seed_website(db, cr, "example.co") is None
    assert len(_website(db, cr)) == 1


def test_the_www_prefix_does_not_hide_the_match(db):
    cr = _company_run(db)
    _finding(db, cr, "industry", "e", "https://www.example.co/about")

    assert seed_website(db, cr, "example.co") is not None
