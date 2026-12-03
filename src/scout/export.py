"""CSV export.

One row per company in fixed columns, with the sources kept alongside, because a
profile without its sources is not what Scout promises.

The columns come from ``scout.profile`` and are the same for every company and every
run. That is the point: a run that names a field for the year it found it produces
good reading and a file nothing can sort. Findings that match no column are not lost
-- they go to ``extras``, with their sources, at the end of the row.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from scout.agent.merge import merge_findings
from scout.agent.sources import read_state_label
from scout.config import Settings
from scout.db import models as m
from scout.db.session import session_scope
from scout.profile import BY_NAME, build_profile, tier_label

IDENTITY_COLUMNS = ["company", "domain", "status"]

# For every profile column, the value and where it came from. Two columns per field
# rather than one, because a value whose source you have to go and look up in the
# database is not usable on its own.
PROFILE_COLUMNS = [
    part
    for name in BY_NAME
    for part in (name, f"{name}__sources")
]

ASSESSMENT_COLUMNS = [
    "core_coverage",
    "corroborated_fields",
    "missing_core_fields",
    "qualification_score",
    "qualification_tier",
    "qualification_rationale",
    "people",
    "summary",
]

RUN_COLUMNS = [
    "facts",
    "inferences",
    "unknowns",
    "evidence_coverage",
    "duration_s",
    "cost_usd",
    "extras_json",
    "findings_json",
]

COLUMNS = [*IDENTITY_COLUMNS, *PROFILE_COLUMNS, *ASSESSMENT_COLUMNS, *RUN_COLUMNS]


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


def _coverage(findings: list[m.Finding]) -> str:
    facts = [f for f in findings if f.kind == m.FindingKind.FACT.value]
    if not facts:
        return ""
    sourced = sum(1 for f in facts if f.evidence)
    return f"{sourced / len(facts):.2f}"


def export_run_csv(settings: Settings, run_id: int, out_path: Path) -> int:
    """Write one row per company in the run. Returns the number of rows."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rows = 0

    with session_scope(settings) as s:
        company_runs = (
            s.query(m.CompanyRun)
            .filter(m.CompanyRun.run_id == run_id)
            .order_by(m.CompanyRun.id)
            .all()
        )

        with out_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS)
            writer.writeheader()

            for cr in company_runs:
                findings = cr.findings
                profile = build_profile(
                    _finding_rows(findings), cr.company.domain
                )
                row: dict[str, str | float] = {
                    "company": cr.company.name or "",
                    "domain": cr.company.domain,
                    "status": cr.status,
                }
                for name, cell in profile.cells.items():
                    row[name] = cell.as_text()
                    row[f"{name}__sources"] = "; ".join(cell.sources)

                corroborated = [
                    n for n, c in profile.cells.items() if c.corroborated
                ]
                row.update(
                    {
                        "core_coverage": f"{profile.coverage():.2f}",
                        "corroborated_fields": "; ".join(corroborated),
                        "missing_core_fields": "; ".join(profile.missing()),
                        "qualification_score": (
                            cr.qualification.score if cr.qualification else ""
                        ),
                        "qualification_tier": (
                            cr.qualification.tier if cr.qualification else ""
                        ),
                        "qualification_rationale": (
                            cr.qualification.rationale or ""
                            if cr.qualification
                            else ""
                        ),
                        "people": "; ".join(
                            f"{p.name} ({p.role})" if p.role else p.name
                            for p in cr.people
                        ),
                        "summary": cr.summary or "",
                        "facts": sum(
                            1 for f in findings if f.kind == m.FindingKind.FACT.value
                        ),
                        "inferences": sum(
                            1
                            for f in findings
                            if f.kind == m.FindingKind.INFERENCE.value
                        ),
                        "unknowns": sum(
                            1
                            for f in findings
                            if f.kind == m.FindingKind.UNKNOWN.value
                        ),
                        "evidence_coverage": _coverage(findings),
                        "duration_s": (
                            f"{cr.duration_s:.1f}" if cr.duration_s else ""
                        ),
                        "cost_usd": (
                            f"{cr.cost_usd:.4f}" if cr.cost_usd is not None else ""
                        ),
                        # Findings that matched no column. Kept so a vocabulary gap
                        # is visible in the output rather than only in the database.
                        "extras_json": json.dumps(
                            [
                                {"field": e.field, "value": e.value,
                                 "sources": e.sources}
                                for e in profile.extras
                            ],
                            default=str,
                        ),
                        "findings_json": json.dumps(
                            [
                                {
                                    "field": f.field,
                                    "value": f.value,
                                    "kind": f.kind,
                                    "sources": [e.source_url for e in f.evidence],
                                }
                                for f in findings
                            ],
                            default=str,
                        ),
                    }
                )
                writer.writerow(row)
                rows += 1
    return rows


# --------------------------------------------------------------- other formats
#
# The CSV above is the format a CRM wants: one row per company, same columns every
# time. It is also the format that loses the most, because a dossier is not flat --
# a claim has several sources, a source has a quote, and a person has routes. So
# three more, each for a job the CSV does badly:
#
#   xlsx      the same rows a person can open, filter and hand to a colleague, with
#             the evidence on its own sheet instead of buried in a JSON column
#   json      everything, nested, for anything that reads it next
#   markdown  the dossier as prose with its sources, to paste into a document
#
# All three are built from one ``_dossier`` so they cannot drift apart or disagree
# about what the run found.


def _dossier(s, cr: m.CompanyRun) -> dict:
    """Everything known about one company in a run, nested rather than flattened."""
    findings = cr.findings
    profile = build_profile(_finding_rows(findings), cr.company.domain)
    merged = merge_findings(
        [r for r in _finding_rows(findings) if r["kind"] != m.FindingKind.UNKNOWN.value],
        company_domain=cr.company.domain,
    )
    verification = cr.verifications[-1] if cr.verifications else None

    return {
        "company": cr.company.name or cr.company.domain,
        "domain": cr.company.domain,
        "country": cr.company.country,
        "status": cr.status,
        "summary": cr.summary or "",
        "error": cr.error,
        "run_id": cr.run_id,
        "company_run_id": cr.id,
        "cost_usd": cr.cost_usd,
        "duration_s": cr.duration_s,
        "core_coverage": profile.coverage(),
        "missing_core_fields": profile.missing(),
        "profile": [
            {
                "field": name,
                "value": cell.as_text(),
                "values": cell.values,
                "kind": cell.kind,
                "tier": cell.tier,
                "tier_label": tier_label(cell.tier),
                "corroborated": cell.corroborated,
                "unread": cell.unread,
                "sources": cell.sources,
                "alternates": cell.alternates,
                "recorded_as": cell.recorded_as,
            }
            for name, cell in profile.cells.items()
        ],
        "extras": [
            {"field": e.field, "value": e.value, "sources": e.sources}
            for e in profile.extras
        ],
        "people": [
            {
                "name": p.name,
                "role": p.role or "",
                "seniority": p.seniority or "",
                "email": (p.contact or {}).get("email", ""),
                "phone": (p.contact or {}).get("phone", ""),
                "profile_url": (p.contact or {}).get("profile", ""),
                "sources": [e.source_url for e in p.evidence],
            }
            for p in cr.people
        ],
        "evidence": [
            {
                "field": f.field,
                "value": "" if f.value is None else str(f.value).strip('"'),
                "kind": f.kind,
                "reason": f.reason or "",
                "confidence": f.confidence,
                "source_url": e.source_url,
                "source_tier": e.source_tier,
                "tier_label": tier_label(e.source_tier),
                "read_state": e.read_state,
                "read_label": read_state_label(e.read_state),
                "quote": e.quote or "",
            }
            for f in findings
            for e in (f.evidence or [None])
            if e is not None
        ],
        "unknowns": [
            {"field": f.field, "reason": f.reason or ""}
            for f in findings
            if f.kind == m.FindingKind.UNKNOWN.value
        ],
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
        "assessment": merged.stats(),
        "qualification": (
            {
                "score": cr.qualification.score,
                "tier": cr.qualification.tier,
                "rationale": cr.qualification.rationale or "",
            }
            if cr.qualification
            else None
        ),
        "verification": (
            {
                "accuracy": verification.accuracy,
                "verbatim": verification.verbatim,
                "paraphrase": verification.paraphrase,
                "not_found": verification.not_found,
                "no_quote": verification.no_quote,
                "unreachable": verification.unreachable,
                "checked_at": verification.created_at.isoformat(),
            }
            if verification
            else None
        ),
        "branches": [
            {
                "name": b.name,
                "question": b.question or "",
                "status": b.status,
                "cost_usd": b.cost_usd,
                "duration_s": b.duration_s,
                "summary": b.summary or "",
            }
            for b in sorted(
                s.query(m.Branch)
                .filter(m.Branch.company_run_id == cr.id)
                .all(),
                key=lambda b: b.id,
            )
        ],
    }


def _run_dossiers(settings: Settings, run_id: int) -> tuple[dict, list[dict]]:
    """The run's own details, and one dossier per company in it."""
    with session_scope(settings) as s:
        run = s.get(m.Run, run_id)
        if run is None:
            raise ValueError(f"no run {run_id}")
        company_runs = (
            s.query(m.CompanyRun)
            .filter(m.CompanyRun.run_id == run_id)
            .order_by(m.CompanyRun.id)
            .all()
        )
        meta = {
            "run_id": run.id,
            "label": run.label or f"Run {run.id}",
            "status": run.status,
            "objectives": run.objectives or "",
            "requested_fields": run.requested_fields or [],
            "icp": run.icp or {},
            "model": run.model,
            "effort": run.effort,
            "engine": run.engine,
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "companies": len(company_runs),
            "cost_usd": sum(c.cost_usd or 0 for c in company_runs),
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        return meta, [_dossier(s, cr) for cr in company_runs]


def export_run_json(settings: Settings, run_id: int, out_path: Path) -> int:
    """The whole run, nested, with every source and quote. Returns companies written.

    The format to reach for when something else is going to read it: nothing is
    flattened, summarised or dropped, and every claim still carries its provenance.
    """
    meta, dossiers = _run_dossiers(settings, run_id)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"run": meta, "companies": dossiers}, indent=2, default=str)
    out_path.write_text(payload, encoding="utf-8")
    return len(dossiers)


def _md_sources(sources: list[str]) -> str:
    return ", ".join(f"`{s}`" for s in sources) if sources else "—"


def export_run_markdown(settings: Settings, run_id: int, out_path: Path) -> int:
    """The run as a document, with the sources inline. Returns companies written.

    For the case the CSV cannot serve: sending the findings to someone who is going
    to read them rather than sort them. Every claim keeps its source and its flags,
    because a dossier that reads well and cannot be checked is the thing Scout exists
    not to produce.
    """
    meta, dossiers = _run_dossiers(settings, run_id)
    out: list[str] = [
        f"# {meta['label']}",
        "",
        f"{meta['companies']} company profile"
        f"{'' if meta['companies'] == 1 else 's'} · "
        f"${meta['cost_usd']:.2f} total · researched with {meta['model']} · "
        f"exported {meta['exported_at'][:10]}",
        "",
    ]
    if meta["objectives"]:
        out += ["> " + meta["objectives"].replace("\n", "\n> "), ""]

    for d in dossiers:
        out += [
            "---",
            "",
            f"## {d['company']}",
            "",
            f"[{d['domain']}](https://{d['domain']}) · {d['status']}"
            + (
                f" · ${d['cost_usd']:.4f}"
                if d["cost_usd"] is not None
                else ""
            )
            + (
                f" · {d['duration_s']:.0f}s"
                if d["duration_s"] is not None
                else ""
            ),
            "",
        ]
        if d["summary"]:
            out += [d["summary"], ""]

        v = d["verification"]
        if v and v["accuracy"] is not None:
            out += [
                f"**Sources re-checked:** {v['accuracy']:.0%} of quotes were found on "
                f"the page they were taken from ({v['verbatim']} word for word, "
                f"{v['paraphrase']} reworded, {v['not_found']} not found, "
                f"{v['unreachable']} pages unreachable).",
                "",
            ]

        out += ["### Profile", "", "| Field | Value | Source | Standing |", "|---|---|---|---|"]
        for cell in d["profile"]:
            if not cell["value"]:
                continue
            standing = []
            if cell["corroborated"]:
                standing.append("corroborated")
            standing.append(cell["tier_label"])
            if cell["unread"]:
                standing.append("**page not opened**")
            value = cell["value"].replace("|", "\\|")
            out.append(
                f"| `{cell['field']}` | {value} | {_md_sources(cell['sources'])} "
                f"| {' · '.join(standing)} |"
            )
        out.append("")

        if d["missing_core_fields"]:
            out += [
                "Not established: "
                + ", ".join(f"`{f}`" for f in d["missing_core_fields"])
                + ".",
                "",
            ]

        if d["people"]:
            out += ["### People", "", "| Name | Role | Email | Phone | Profile |", "|---|---|---|---|---|"]
            for p in d["people"]:
                out.append(
                    f"| {p['name']} | {p['role'] or '—'} | {p['email'] or '—'} "
                    f"| {p['phone'] or '—'} | {p['profile_url'] or '—'} |"
                )
            out.append("")

        if d["conflicts"]:
            out += ["### Sources disagree", ""]
            for c in d["conflicts"]:
                out.append(f"- **{c['field']}**")
                for val in c["values"]:
                    out.append(
                        f"  - {val['value']} — {_md_sources(val['sources'])}"
                    )
            out.append("")

        if d["unknowns"]:
            out += ["### Looked for and not found", ""]
            for u in d["unknowns"]:
                out.append(f"- **{u['field']}** — {u['reason']}")
            out.append("")

        out += ["### Evidence", "", "| Field | Quote | Source | Read |", "|---|---|---|---|"]
        for e in d["evidence"]:
            if not e["quote"]:
                continue
            quote = e["quote"][:200].replace("|", "\\|").replace("\n", " ")
            out.append(
                f"| `{e['field']}` | “{quote}” | [{e['source_url'][:60]}]"
                f"({e['source_url']}) | {e['read_label']} |"
            )
        out.append("")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    document = "\n".join(out)
    out_path.write_text(document, encoding="utf-8")
    return len(dossiers)


# Four sheets, because a dossier has four shapes and forcing them into one is what
# makes a spreadsheet unreadable. Order matters: the summary is what opens.
_XLSX_PROFILE_COLUMNS = [
    ("company", 26),
    ("domain", 24),
    ("status", 10),
    ("core_coverage", 13),
    ("fit_score", 10),
    ("fit_tier", 10),
    ("people", 8),
    ("corroborated", 13),
    ("unopened_sources", 16),
    ("cost_usd", 10),
    ("duration_s", 11),
    ("summary", 70),
]


def _style_header(ws, widths: list[int]) -> None:
    """Bold, frozen, filtered, and wide enough to read. Done once, here.

    Every sheet gets the same treatment, so the file looks like one thing rather
    than four exports in a trench coat.
    """
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="2F3B52")
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 22
    ws.freeze_panes = "A2"
    for i, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions


def export_run_xlsx(settings: Settings, run_id: int, out_path: Path) -> int:
    """The run as a workbook. Returns the number of companies written.

    What the CSV is for a machine, this is for a person: the profile rows they can
    sort, then the people, the evidence with its quotes, and what the re-check of
    every source found -- each on its own sheet, with the columns wide enough to read
    and the header frozen.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    meta, dossiers = _run_dossiers(settings, run_id)
    wb = Workbook()

    # ---------------------------------------------------------------- companies
    ws = wb.active
    ws.title = "Companies"
    ws.append([name for name, _ in _XLSX_PROFILE_COLUMNS])
    for d in dossiers:
        q = d["qualification"] or {}
        unopened = sum(
            1 for c in d["profile"] if c["value"] and c["unread"]
        )
        ws.append(
            [
                d["company"],
                d["domain"],
                d["status"],
                round(d["core_coverage"], 2),
                q.get("score"),
                q.get("tier"),
                len(d["people"]),
                d["assessment"].get("corroborated"),
                unopened,
                round(d["cost_usd"], 4) if d["cost_usd"] is not None else None,
                round(d["duration_s"], 1) if d["duration_s"] is not None else None,
                d["summary"],
            ]
        )
    _style_header(ws, [w for _, w in _XLSX_PROFILE_COLUMNS])
    for row in ws.iter_rows(min_row=2, min_col=12, max_col=12):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    # ------------------------------------------------------------------ profile
    ws = wb.create_sheet("Profile")
    ws.append(
        [
            "company", "field", "value", "standing", "sources",
            "page opened", "other values recorded",
        ]
    )
    for d in dossiers:
        for cell in d["profile"]:
            if not cell["value"]:
                continue
            standing = "corroborated" if cell["corroborated"] else cell["tier_label"]
            ws.append(
                [
                    d["company"],
                    cell["field"],
                    cell["value"],
                    standing,
                    "; ".join(cell["sources"]),
                    "no -- from a search result" if cell["unread"] else "yes",
                    "; ".join(cell["alternates"]),
                ]
            )
    _style_header(ws, [24, 22, 60, 14, 30, 24, 40])

    # ------------------------------------------------------------------- people
    ws = wb.create_sheet("People")
    ws.append(["company", "name", "role", "email", "phone", "profile", "sources"])
    for d in dossiers:
        for p in d["people"]:
            ws.append(
                [
                    d["company"], p["name"], p["role"], p["email"], p["phone"],
                    p["profile_url"], "; ".join(p["sources"]),
                ]
            )
    _style_header(ws, [24, 24, 34, 30, 18, 38, 40])

    # ----------------------------------------------------------------- evidence
    ws = wb.create_sheet("Evidence")
    ws.append(
        ["company", "field", "value", "quote", "source", "standing", "page opened"]
    )
    for d in dossiers:
        for e in d["evidence"]:
            ws.append(
                [
                    d["company"], e["field"], e["value"], e["quote"],
                    e["source_url"], e["tier_label"], e["read_label"],
                ]
            )
    _style_header(ws, [22, 20, 40, 60, 44, 12, 20])
    # The source column is a URL: make it one, so the sheet is checkable by clicking
    # rather than by copying text out of it.
    link = Font(color="1A4FA0", underline="single")
    for row in ws.iter_rows(min_row=2, min_col=5, max_col=5):
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith("http"):
                cell.hyperlink = cell.value
                cell.font = link
    for row in ws.iter_rows(min_row=2, min_col=4, max_col=4):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    # ------------------------------------------------------------- what we lack
    ws = wb.create_sheet("Not found")
    ws.append(["company", "field", "where we looked and what was missing"])
    for d in dossiers:
        for u in d["unknowns"]:
            ws.append([d["company"], u["field"], u["reason"]])
    _style_header(ws, [24, 26, 90])
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=3):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    # ------------------------------------------------------------ the run itself
    ws = wb.create_sheet("About this run")
    ws.append(["field", "value"])
    about = [
        ("Run", meta["label"]),
        ("Run id", meta["run_id"]),
        ("Status", meta["status"]),
        ("Objectives", meta["objectives"]),
        ("Requested fields", ", ".join(meta["requested_fields"])),
        ("Model", meta["model"]),
        ("Effort", meta["effort"]),
        ("Engine", meta["engine"]),
        ("Companies", meta["companies"]),
        ("Total cost (USD)", round(meta["cost_usd"], 4)),
        ("Started", meta["created_at"]),
        ("Finished", meta["finished_at"]),
        ("Exported", meta["exported_at"]),
    ]
    for d in dossiers:
        v = d["verification"]
        if v and v["accuracy"] is not None:
            about.append(
                (
                    f"Sources re-checked — {d['domain']}",
                    f"{v['accuracy']:.0%} of quotes found on their cited page "
                    f"({v['verbatim']} verbatim, {v['paraphrase']} reworded, "
                    f"{v['not_found']} not found, {v['unreachable']} unreachable), "
                    f"checked {v['checked_at'][:16].replace('T', ' ')}",
                )
            )
    for key, value in about:
        ws.append([key, value])
    _style_header(ws, [30, 100])
    for row in ws.iter_rows(min_row=2, min_col=1, max_col=1):
        for cell in row:
            cell.font = Font(bold=True)
    for row in ws.iter_rows(min_row=2, min_col=2, max_col=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return len(dossiers)
