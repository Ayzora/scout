"""Read the database into the shapes the dashboard asks for.

Kept apart from the HTTP layer so each query can be tested without a server, and so
the dashboard cannot grow its own idea of what a finding is. Everything here is a
plain dict: the API serialises, it does not interpret.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func

from scout.api.narrate import describe, phase
from scout.config import Settings
from scout.db import models as m
from scout.db.session import session_scope
from scout.agent.sources import is_read, read_state_label, source_tier
from scout.profile import build_profile, tier_label


def _finding_rows(findings: list[m.Finding]) -> list[dict]:
    """Findings in the shape ``build_profile`` reads: one row per evidence row.

    Not one row per finding. Corroboration is counted from the distinct hosts behind
    a claim, so a claim confirmed by three sites has to arrive as three rows -- taking
    only the first citation would quietly cap every claim in the run at one source.
    A finding with no evidence still produces one row, because it is still a claim.
    """
    rows: list[dict] = []
    for f in findings:
        if not f.evidence:
            rows.append(
                {
                    "field": f.field,
                    "value": f.value,
                    "kind": f.kind,
                    "source_url": "",
                    "read_state": None,
                    "finding_id": f.id,
                }
            )
            continue
        for e in f.evidence:
            rows.append(
                {
                    "field": f.field,
                    "value": f.value,
                    "kind": f.kind,
                    "source_url": e.source_url,
                    "read_state": e.read_state,
                    "finding_id": f.id,
                }
            )
    return rows


def _step_row(st: m.Step) -> dict:
    data = st.tool_input if isinstance(st.tool_input, dict) else {}
    row = {
        "seq": st.seq,
        "type": st.type,
        "tool": st.tool_name,
        "input": st.tool_input,
        "output": st.output_summary,
        "url": st.url,
        "screenshot": st.screenshot_path,
        "duration_ms": st.duration_ms,
        "branch_id": st.branch_id,
        # The escalation decision, which is the interesting part of a trace: most
        # pages are read directly and only some need a browser.
        "escalated": bool(data.get("escalated")),
        "reason": data.get("reason"),
        # True only on the step that actually opened the window, so the dashboard can
        # explain the thing the operator is watching happen.
        "browser_launched": bool(data.get("browser_launched")),
    }
    row["narration"] = describe(row)
    return row


def _latest_steps(s, company_run_ids: list[int]) -> dict[int, m.Step]:
    """The newest step for each company run, in one query.

    The live view needs the last line, not the whole trace: a company that has taken
    sixty steps should cost the same to poll as one that has taken two.
    """
    if not company_run_ids:
        return {}
    newest = (
        s.query(
            m.Step.company_run_id.label("cr"),
            func.max(m.Step.seq).label("seq"),
        )
        .filter(m.Step.company_run_id.in_(company_run_ids))
        .group_by(m.Step.company_run_id)
        .subquery()
    )
    rows = (
        s.query(m.Step)
        .join(
            newest,
            (m.Step.company_run_id == newest.c.cr) & (m.Step.seq == newest.c.seq),
        )
        .all()
    )
    return {r.company_run_id: r for r in rows}


def _step_counts(s, company_run_ids: list[int]) -> dict[int, int]:
    if not company_run_ids:
        return {}
    rows = (
        s.query(m.Step.company_run_id, func.count(m.Step.id))
        .filter(m.Step.company_run_id.in_(company_run_ids))
        .group_by(m.Step.company_run_id)
        .all()
    )
    return dict(rows)


def list_runs(
    settings: Settings, limit: int = 50, archived: bool = False
) -> list[dict]:
    """The runs, newest first. Archived ones are asked for separately or not at all."""
    with session_scope(settings) as s:
        query = s.query(m.Run)
        query = (
            query.filter(m.Run.archived_at.isnot(None))
            if archived
            else query.filter(m.Run.archived_at.is_(None))
        )
        runs = query.order_by(m.Run.id.desc()).limit(limit).all()
        out = []
        for run in runs:
            companies = run.company_runs
            done = [c for c in companies if c.status == m.Status.DONE.value]
            cost = sum(c.cost_usd or 0 for c in companies)
            out.append(
                {
                    "id": run.id,
                    "label": run.label,
                    "status": run.status,
                    "objectives": run.objectives,
                    "icp": run.icp,
                    "model": run.model,
                    "engine": run.engine,
                    "created_at": run.created_at.isoformat() if run.created_at else None,
                    "finished_at": (
                        run.finished_at.isoformat() if run.finished_at else None
                    ),
                    "archived_at": (
                        run.archived_at.isoformat() if run.archived_at else None
                    ),
                    "companies": len(companies),
                    "companies_done": len(done),
                    "companies_failed": len(
                        [c for c in companies if c.status == m.Status.FAILED.value]
                    ),
                    "cost_usd": round(cost, 4) if cost else 0.0,
                }
            )
        return out


def get_run(settings: Settings, run_id: int) -> dict | None:
    with session_scope(settings) as s:
        run = s.get(m.Run, run_id)
        if run is None:
            return None
        ordered = sorted(run.company_runs, key=lambda c: c.id)
        ids = [cr.id for cr in ordered]
        latest = _latest_steps(s, ids)
        counts = _step_counts(s, ids)
        branch_names = dict(
            s.query(m.Branch.id, m.Branch.name)
            .filter(m.Branch.company_run_id.in_(ids))
            .all()
        ) if ids else {}

        companies = []
        for cr in ordered:
            facts = [f for f in cr.findings if f.kind == m.FindingKind.FACT.value]
            step = latest.get(cr.id)
            # Before the first step there is no page to report, so the status says what
            # is happening instead. A blank line during the planning call reads as a hang.
            if step is not None and cr.status == m.Status.RUNNING.value:
                activity = _step_row(step)["narration"]
                working_on = branch_names.get(step.branch_id)
            elif step is not None and cr.status != m.Status.RUNNING.value:
                activity = phase(cr.status)
                working_on = None
            else:
                activity = phase(cr.status)
                working_on = None
            companies.append(
                {
                    "id": cr.id,
                    "domain": cr.company.domain,
                    "name": cr.company.name,
                    "status": cr.status,
                    "facts": len(facts),
                    "unknowns": len(
                        [
                            f
                            for f in cr.findings
                            if f.kind == m.FindingKind.UNKNOWN.value
                        ]
                    ),
                    "people": len(cr.people),
                    "steps": counts.get(cr.id, 0),
                    "activity": activity,
                    "working_on": working_on,
                    # Whether there is a rendered page to show. The run page offers
                    # to show it rather than showing it unasked: a picture of a
                    # browser appearing on its own is the thing being fixed, not a
                    # smaller version of it.
                    "has_view": bool(step is not None and step.screenshot_path),
                    "page_url": step.url if step is not None else None,
                    "duration_s": cr.duration_s,
                    "cost_usd": cr.cost_usd,
                    "summary": cr.summary,
                    "error": cr.error,
                    "score": cr.qualification.score if cr.qualification else None,
                    "tier": cr.qualification.tier if cr.qualification else None,
                }
            )
        return {
            "id": run.id,
            "label": run.label,
            "status": run.status,
            "objectives": run.objectives,
            "icp": run.icp,
            "requested_fields": run.requested_fields,
            "model": run.model,
            "engine": run.engine,
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "companies": companies,
            # The one line the run page leads with: whatever the company currently
            # being researched is doing.
            "activity": next(
                (
                    {
                        **c["activity"],
                        "domain": c["domain"],
                        "working_on": c["working_on"],
                        "company_run_id": c["id"],
                        "has_view": c["has_view"],
                        "page_url": c["page_url"],
                    }
                    for c in companies
                    if c["status"] == m.Status.RUNNING.value
                ),
                None,
            ),
        }


def get_company_run(settings: Settings, company_run_id: int) -> dict | None:
    from scout.agent.merge import merge_findings

    with session_scope(settings) as s:
        cr = s.get(m.CompanyRun, company_run_id)
        if cr is None:
            return None

        rows = _finding_rows(cr.findings)
        profile = build_profile(rows, cr.company.domain)
        merged = merge_findings(
            [r for r in rows if r["kind"] != m.FindingKind.UNKNOWN.value],
            company_domain=cr.company.domain,
        )

        branches = [
            {
                "id": b.id,
                "parent_id": b.parent_branch_id,
                "name": b.name,
                "question": b.question,
                "depth": b.depth,
                "status": b.status,
                "cost_usd": b.cost_usd,
                "duration_s": b.duration_s,
                "web_searches": b.web_searches,
                "summary": b.summary,
                "error": b.error,
            }
            for b in sorted(
                s.query(m.Branch)
                .filter(m.Branch.company_run_id == cr.id)
                .all(),
                key=lambda b: b.id,
            )
        ]

        return {
            "id": cr.id,
            "run_id": cr.run_id,
            "domain": cr.company.domain,
            "name": cr.company.name,
            "status": cr.status,
            "summary": cr.summary,
            "error": cr.error,
            "duration_s": cr.duration_s,
            "cost_usd": cr.cost_usd,
            "tokens": {
                "input": cr.input_tokens,
                "output": cr.output_tokens,
                "cache_read": cr.cache_read_tokens,
                "cache_write": cr.cache_write_tokens,
            },
            "profile": [
                {
                    "field": name,
                    "value": cell.as_text(),
                    "values": cell.values,
                    "kind": cell.kind,
                    "sources": cell.sources,
                    "source_urls": cell.source_urls,
                    "tier": cell.tier,
                    "tier_label": tier_label(cell.tier),
                    "corroborated": cell.corroborated,
                    "unread": cell.unread,
                    "alternates": cell.alternates,
                    "recorded_as": cell.recorded_as,
                    "filled": cell.filled,
                }
                for name, cell in profile.cells.items()
            ],
            # The routes to the business itself, pulled out of the profile so the
            # dashboard does not have to know which columns count as contact details.
            "contact_routes": [
                {
                    "field": name,
                    "value": profile.cells[name].as_text(),
                    "values": profile.cells[name].values,
                    "sources": profile.cells[name].sources,
                    "source_urls": profile.cells[name].source_urls,
                    "unread": profile.cells[name].unread,
                    "tier": profile.cells[name].tier,
                    "tier_label": tier_label(profile.cells[name].tier),
                    "corroborated": profile.cells[name].corroborated,
                }
                for name in (
                    "contact_email",
                    "contact_phone",
                    "social_profiles",
                    "headquarters_location",
                )
                if name in profile.cells and profile.cells[name].filled
            ],
            "coverage": profile.coverage(),
            "missing": profile.missing(),
            "extras": [
                {"field": e.field, "value": e.value, "sources": e.sources}
                for e in profile.extras
            ],
            "assessment": {
                **merged.stats(),
                "conflicts": [
                    {
                        "field": c.field,
                        "values": [
                            {"value": str(cl.value), "sources": sorted(cl.hosts)}
                            for cl in c.claims
                        ],
                    }
                    for c in merged.conflicts
                ],
            },
            # The last time every cited page was reopened and the quotes re-read.
            # Null until someone asks for it; the dashboard offers the button.
            "verification": (
                {
                    "accuracy": v.accuracy,
                    "verbatim": v.verbatim,
                    "paraphrase": v.paraphrase,
                    "not_found": v.not_found,
                    "no_quote": v.no_quote,
                    "unreachable": v.unreachable,
                    "checked_at": v.created_at,
                    "duration_s": v.duration_s,
                    "failures": [
                        c
                        for c in (v.checks or [])
                        if c.get("verdict") in ("not_found", "no_quote")
                    ],
                    "unreachable_rows": [
                        c
                        for c in (v.checks or [])
                        if c.get("verdict") == "unreachable"
                    ],
                }
                if (v := (cr.verifications[-1] if cr.verifications else None))
                else None
            ),
            "qualification": (
                {
                    "score": cr.qualification.score,
                    "tier": cr.qualification.tier,
                    "rationale": cr.qualification.rationale,
                    "matched": (cr.qualification.icp_match or {}).get("matched", []),
                    "missed": (cr.qualification.icp_match or {}).get("missed", []),
                }
                if cr.qualification
                else None
            ),
            # Ordered by how reachable each person is, not by the order the agent
            # happened to find them: someone with a published work address is the
            # answer to "who do I write to", and a name with no route is context.
            "people": sorted(
                (
                    {
                        "name": p.name,
                        "role": p.role,
                        "contact": p.contact or {},
                        "profile_url": (p.contact or {}).get("profile"),
                        "kind": p.kind,
                        "sources": [e.source_url for e in p.evidence],
                        # The weakest source behind this person, which is what the
                        # interface flags. A name that rests only on a directory is
                        # usable and has to say that it is.
                        "tier": max(
                            (
                                source_tier(e.source_url, cr.company.domain)
                                for e in p.evidence
                            ),
                            default=None,
                        ),
                        "reachable": bool(p.contact),
                    }
                    for p in cr.people
                ),
                key=lambda person: (
                    not person["reachable"],
                    person["tier"] or 9,
                    person["name"],
                ),
            ),
            "findings": [
                {
                    "id": f.id,
                    "field": f.field,
                    "value": f.value,
                    "kind": f.kind,
                    "confidence": f.confidence,
                    "reason": f.reason,
                    "branch_id": f.branch_id,
                    "evidence": [
                        {
                            "url": e.source_url,
                            "quote": e.quote,
                            "tier": e.source_tier,
                            "tier_label": tier_label(e.source_tier),
                            "read_state": e.read_state,
                            "read_label": read_state_label(e.read_state),
                            # Null means recorded before the check existed, which is
                            # not the same as failing it.
                            "unread": e.read_state is not None
                            and not is_read(e.read_state),
                        }
                        for e in f.evidence
                    ],
                }
                for f in cr.findings
            ],
            "branches": branches,
        }


def get_steps(settings: Settings, company_run_id: int) -> list[dict]:
    """The agent's trace: what it did, in order, in words, and how long each took."""
    with session_scope(settings) as s:
        steps = (
            s.query(m.Step)
            .filter(m.Step.company_run_id == company_run_id)
            .order_by(m.Step.seq)
            .all()
        )
        return [_step_row(st) for st in steps]


def totals(settings: Settings) -> dict[str, Any]:
    with session_scope(settings) as s:
        return {
            "runs": s.query(func.count(m.Run.id)).scalar() or 0,
            "companies": s.query(func.count(func.distinct(m.Company.id))).scalar() or 0,
            "findings": s.query(func.count(m.Finding.id)).scalar() or 0,
            "people": s.query(func.count(m.Person.id)).scalar() or 0,
            "spend_usd": round(
                s.query(func.sum(m.CompanyRun.cost_usd)).scalar() or 0.0, 4
            ),
        }


def verifications(settings: Settings, run_id: int) -> list[dict]:
    """The latest source re-check for each company in a run.

    One row per company rather than per check, because the question the dashboard is
    asking is "does this run's evidence still hold up", and the answer is a number
    per company.
    """
    with session_scope(settings) as s:
        out = []
        for cr in (
            s.query(m.CompanyRun)
            .filter(m.CompanyRun.run_id == run_id)
            .order_by(m.CompanyRun.id)
            .all()
        ):
            latest = cr.verifications[-1] if cr.verifications else None
            out.append(
                {
                    "company_run_id": cr.id,
                    "domain": cr.company.domain,
                    "accuracy": latest.accuracy if latest else None,
                    "verbatim": latest.verbatim if latest else None,
                    "paraphrase": latest.paraphrase if latest else None,
                    "not_found": latest.not_found if latest else None,
                    "no_quote": latest.no_quote if latest else None,
                    "unreachable": latest.unreachable if latest else None,
                    "checked_at": latest.created_at if latest else None,
                    "failures": (
                        [
                            c
                            for c in (latest.checks or [])
                            if c.get("verdict") in ("not_found", "no_quote")
                        ]
                        if latest
                        else []
                    ),
                }
            )
        return out


def latest_screenshot(settings: Settings, company_run_id: int) -> str | None:
    """The newest screenshot path recorded for a company run, if any."""
    with session_scope(settings) as s:
        row = (
            s.query(m.Step.screenshot_path)
            .filter(
                m.Step.company_run_id == company_run_id,
                m.Step.screenshot_path.isnot(None),
            )
            .order_by(m.Step.seq.desc())
            .first()
        )
        return row[0] if row else None
