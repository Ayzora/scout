"""Archiving, restoring and deleting whole runs, as opposed to reading them.

Clearing a run away is two decisions, not one, because the two are not the same size.
Archiving takes a run out of the list and costs nothing: the money for it has already
been spent and the findings are what it bought, so getting it off the screen must not
mean destroying it. Deleting is the irreversible one, and it is only reachable from the
archive -- you have to have said it twice, in two places.

Deleting is also the only destructive thing this tool does to its own data, so the
counting and the file removal live here together. Both the API and the command line
call this module, and neither gets its own idea of what a run is made of.

A run is the top of a tree: company runs hang off it, and findings, people, steps,
branches, evidence and the qualification hang off those. Most of that is cascaded by
the ORM or by SQLite, and the exceptions are handled explicitly below rather than left
to fail as a foreign-key error halfway through.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select

from scout.config import Settings
from scout.db import models as m
from scout.db.session import session_scope


@dataclass
class Moved:
    """What an archive or restore touched."""

    runs: list[int] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)
    refused: dict[int, str] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"runs": self.runs, "missing": self.missing, "refused": self.refused}


def _collect(s, wanted: list[int]) -> tuple[dict, list[int]]:
    runs = {r.id: r for r in s.scalars(select(m.Run).where(m.Run.id.in_(wanted))).all()}
    return runs, [i for i in wanted if i not in runs]


def _unfinished(run: m.Run) -> bool:
    return run.status in (m.Status.RUNNING.value, m.Status.PENDING.value)


def archive_runs(settings: Settings, run_ids: list[int]) -> Moved:
    """Take runs out of the list without taking them out of the database.

    An unfinished run is refused: archiving something a worker is still writing to
    would hide it while it carried on spending money.
    """
    out = Moved()
    wanted = list(dict.fromkeys(int(i) for i in run_ids))
    if not wanted:
        return out
    now = datetime.now(timezone.utc)
    with session_scope(settings) as s:
        runs, out.missing = _collect(s, wanted)
        for run_id in wanted:
            run = runs.get(run_id)
            if run is None:
                continue
            if _unfinished(run):
                out.refused[run_id] = (
                    f"run {run_id} is still {run.status}; it cannot be archived while "
                    "it is working"
                )
                continue
            if run.archived_at is None:
                run.archived_at = now
            out.runs.append(run_id)
    return out


def restore_runs(settings: Settings, run_ids: list[int]) -> Moved:
    """Put archived runs back in the list."""
    out = Moved()
    wanted = list(dict.fromkeys(int(i) for i in run_ids))
    if not wanted:
        return out
    with session_scope(settings) as s:
        runs, out.missing = _collect(s, wanted)
        for run_id in wanted:
            run = runs.get(run_id)
            if run is None:
                continue
            run.archived_at = None
            out.runs.append(run_id)
    return out


@dataclass
class Deletion:
    """What a delete actually removed, so the interface can say rather than imply."""

    runs: list[int] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)
    refused: dict[int, str] = field(default_factory=dict)
    company_runs: int = 0
    findings: int = 0
    people: int = 0
    steps: int = 0
    screenshot_dirs: int = 0
    companies: int = 0

    def as_dict(self) -> dict:
        return {
            "deleted": self.runs,
            "missing": self.missing,
            "refused": self.refused,
            "company_runs": self.company_runs,
            "findings": self.findings,
            "people": self.people,
            "steps": self.steps,
            "screenshot_dirs": self.screenshot_dirs,
            "companies": self.companies,
        }


def reset_runs(settings: Settings) -> Deletion:
    """Delete every run, so the totals start again from nothing.

    For clearing out trial runs: the counters on the dashboard are the real row counts,
    so there is nothing to zero on its own, and a counter that disagreed with the
    archive underneath it would be worse than no button at all.

    Unarchived runs are included, because selecting all of them by hand to archive
    first is the thing this exists to avoid. The archive requirement is replaced by
    the interface asking once and saying what will go. A run still going is refused
    by ``delete_runs``, as it is everywhere else.

    Companies outlive the runs that found them, keyed by domain and reused by later
    ones, so cascading from runs alone would leave the identities behind and the
    company count standing after a reset that claimed to clear everything.
    """
    with session_scope(settings) as s:
        run_ids = list(s.scalars(select(m.Run.id)).all())

    out = delete_runs(settings, run_ids, only_archived=False)

    with session_scope(settings) as s:
        for company in s.scalars(select(m.Company)).all():
            if not company.company_runs:
                s.delete(company)
                out.companies += 1

    return out


def delete_runs(
    settings: Settings, run_ids: list[int], *, only_archived: bool = True
) -> Deletion:
    """Delete runs and everything recorded under them. Irreversible.

    A run that is not archived is refused: deleting is meant to be the second thing you
    say about a run, from the archive, rather than one mis-click in the main list.
    ``only_archived=False`` is for the command line, where naming a run id explicitly is
    the deliberate act that the archive provides in the interface.

    An unfinished run is always refused: deleting the rows a worker is still writing to
    would leave it inserting children of a parent that no longer exists.

    Refusals are reported per run and the rest are still deleted -- a batch that gave up
    because one member was busy would be the more annoying answer.
    """
    out = Deletion()
    wanted = list(dict.fromkeys(int(i) for i in run_ids))
    if not wanted:
        return out

    with session_scope(settings) as s:
        runs = {
            r.id: r
            for r in s.scalars(select(m.Run).where(m.Run.id.in_(wanted))).all()
        }
        out.missing = [i for i in wanted if i not in runs]

        for run_id in wanted:
            run = runs.get(run_id)
            if run is None:
                continue
            if _unfinished(run):
                out.refused[run_id] = (
                    f"run {run_id} is still {run.status}; stop it before deleting it"
                )
                continue
            if only_archived and run.archived_at is None:
                out.refused[run_id] = (
                    f"run {run_id} is not archived. Archive it first -- deleting is "
                    "only possible from the archive, and cannot be undone"
                )
                continue

            company_run_ids = [cr.id for cr in run.company_runs]
            finding_ids = [f.id for cr in run.company_runs for f in cr.findings]

            # Reviews point at findings and are not cascaded from either side, so they
            # go first or the delete fails on the foreign key rather than completing.
            if finding_ids:
                for review in s.scalars(
                    select(m.Review).where(m.Review.finding_id.in_(finding_ids))
                ).all():
                    s.delete(review)

            out.company_runs += len(company_run_ids)
            out.findings += len(finding_ids)
            out.people += sum(len(cr.people) for cr in run.company_runs)
            out.steps += sum(len(cr.steps) for cr in run.company_runs)

            s.delete(run)
            out.runs.append(run_id)

    # The screenshots are the only part of a run that is not in the database. Removed
    # after the rows, so a failure here leaves orphaned images rather than rows whose
    # pictures have gone.
    for run_id in out.runs:
        directory = settings.screenshot_dir / f"run-{run_id}"
        if directory.is_dir():
            shutil.rmtree(directory, ignore_errors=True)
            out.screenshot_dirs += 1

    return out
