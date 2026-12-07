"""Writes findings, people, evidence and the agent trace to the database.

Separated from the tool definitions so the persistence rules can be tested without
an API key or a browser.

One guard lives here that is worth naming: ``record_finding`` checks the claimed
``evidence_url`` against the pages the browser actually opened. A model that writes a
plausible-looking URL it never visited is the main failure mode for evidence-backed
extraction, and this turns it from an invisible problem into a warning the agent sees
and a flag the evaluation harness can count.

The result of that check is also *stored*, on the evidence row, as ``read_state``.
Warning the agent is not enough on its own: in testing the agent was told, agreed in
its summary that it had not opened the register, and the dossier still showed six
tier-1 citations that looked exactly like pages it had read.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlparse

from sqlalchemy import func

from scout.profile import canonical_field
from scout.agent.sources import (
    READ_OPENED,
    READ_SAME_HOST,
    READ_UNREAD,
    source_tier,
)
from scout.config import Settings
from scout.db import models as m
from scout.db.session import session_scope


class Duplicate(ValueError):
    """Raised when a claim restates one this run already holds.

    A ValueError subclass on purpose: the tools already catch ValueError per entry
    and report it back to the agent without losing the rest of the call, so a
    duplicate is reported the same way a malformed one is.
    """


@dataclass
class PageContext:
    """Where the browser is right now, so evidence can be tied to it."""

    url: str = ""
    title: str = ""
    screenshot_path: str | None = None


@dataclass
class Recorder:
    settings: Settings
    company_run_id: int
    # Which branch is recording. None for a run that is one flat conversation.
    branch_id: int | None = None
    # The company's own domain, so a URL on it can be recognised as the company
    # speaking about itself rather than a third party reporting on it.
    company_domain: str | None = None

    page: PageContext = field(default_factory=PageContext)
    visited_urls: set[str] = field(default_factory=set)
    fetched_urls: set[str] = field(default_factory=set)
    # Hosts that served a bot-protection challenge or refused the session. Anything
    # cited to one of these came from somewhere other than the page, whatever URL the
    # agent writes down, so the host is remembered rather than only the one attempt.
    blocked_hosts: set[str] = field(default_factory=set)
    _seq: int = 0
    unsourced_claims: int = 0
    finished: bool = False
    final_summary: str | None = None
    # Organisations a branch thinks are worth their own branch. Named by the agent,
    # capped and run by the orchestrator, so depth never escapes into the prompt.
    followups: list[dict] = field(default_factory=list)

    # ------------------------------------------------------------------ trace

    def _next_seq(self) -> int:
        """The next step number for this company run.

        ``seq`` is unique per company run but each branch has its own Recorder, so a
        counter starting from zero in each one collides as soon as a second branch
        takes a step. Seeded from the database the first time, then kept in memory.

        This is the first thing branching broke, and it broke quietly: the agent kept
        working and recorded what it could through other tools, so the run looked
        successful while losing findings.
        """
        if self._seq == 0:
            with session_scope(self.settings) as s:
                highest = (
                    s.query(func.max(m.Step.seq))
                    .filter(m.Step.company_run_id == self.company_run_id)
                    .scalar()
                )
            self._seq = highest or 0
        return self._seq + 1

    def log_step(
        self,
        *,
        step_type: str,
        tool_name: str | None = None,
        tool_input: dict | None = None,
        output_summary: str | None = None,
        url: str | None = None,
        screenshot_path: str | None = None,
        duration_ms: int | None = None,
    ) -> int:
        self._seq = self._next_seq()
        with session_scope(self.settings) as s:
            s.add(
                m.Step(
                    company_run_id=self.company_run_id,
                    branch_id=self.branch_id,
                    seq=self._seq,
                    type=step_type,
                    tool_name=tool_name,
                    tool_input=tool_input,
                    output_summary=(output_summary or "")[:4000] or None,
                    url=url,
                    screenshot_path=screenshot_path,
                    duration_ms=duration_ms,
                )
            )
        return self._seq

    @property
    def step_count(self) -> int:
        return self._seq

    # --------------------------------------------------------------- evidence

    def _provenance(self, evidence_url: str) -> tuple[str, str | None]:
        """How well this citation is grounded, and what to tell the agent about it.

        Returns the read state to store and an optional warning. The state is stored
        because the warning is ephemeral: the agent reads it, often says something
        sensible about it in its summary, and the dossier still shows a citation that
        looks like any other. Only the stored state reaches the dashboard, the export
        and the person deciding whether to trust the row.
        """
        if not evidence_url:
            self.unsourced_claims += 1
            return READ_UNREAD, "no evidence_url was supplied"
        if evidence_url in self.visited_urls or evidence_url in self.fetched_urls:
            return READ_OPENED, None

        host = urlparse(evidence_url).netloc
        if host and host in self.blocked_hosts:
            self.unsourced_claims += 1
            return READ_UNREAD, (
                f"{host} refused this session a page, so anything you have from it "
                "came from a search result rather than the page. Recorded as not "
                "opened. Do not cite it as though you had read the record."
            )

        known_hosts = {
            urlparse(u).netloc for u in (self.visited_urls | self.fetched_urls)
        }
        if host and host in known_hosts:
            # Previously this passed silently. It is the state that produced the
            # worst row in testing: a register's search page was opened, the detail
            # page never was, and facts from a search snippet were cited to the
            # detail URL as sound register evidence.
            self.unsourced_claims += 1
            return READ_SAME_HOST, (
                f"evidence_url {evidence_url!r} was not opened -- only another page "
                f"on {host} was. Recorded as unread. Open this URL itself if the "
                "claim rests on it."
            )

        self.unsourced_claims += 1
        return READ_UNREAD, (
            f"evidence_url {evidence_url!r} is not a page this session opened. "
            "If you read it via search results, open it before citing it."
        )

    def _screenshot_for(self, evidence_url: str) -> str | None:
        """Attach the current screenshot only if the evidence is the open page."""
        if evidence_url and evidence_url == self.page.url:
            return self.page.screenshot_path
        return None


    # ------------------------------------------------- one answer per question

    def _same_column(self, field_name: str) -> str:
        """The profile column a recorded field name belongs to.

        Branches name the same column differently -- "formation date (state record)"
        and "founded" are one question -- so agreement has to be judged on the column
        rather than on the string the branch happened to write.
        """
        from scout.profile import canonical_field

        return canonical_field(field_name) or field_name.strip().lower()

    def _already_held(self, s, field_name: str, value) -> m.Finding | None:
        """An existing claim in this run that this one restates.

        Returns the row the new evidence belongs on, or None when the claim is new.

        What happens next matters more than it looks. The obvious move -- refuse the
        duplicate -- is wrong: branches research independently, so the second branch
        to reach a fact is the corroboration, and corroboration is counted across the
        distinct hosts behind one claim. Dropping the second recording would leave a
        tidy dossier in which nothing is ever confirmed twice.

        So a restatement is not rejected and not duplicated either. Its evidence is
        attached to the claim already held, which is what it actually is: another
        page saying the same thing.

        A longer, more specific value is not a restatement and is allowed its own row,
        so the profile can prefer it.
        """
        from scout.agent.merge import normalise_value, values_agree

        column = self._same_column(field_name)
        incoming = normalise_value(value)
        if not incoming:
            return None
        for existing in (
            s.query(m.Finding)
            .filter(
                m.Finding.company_run_id == self.company_run_id,
                m.Finding.kind.in_(
                    (m.FindingKind.FACT.value, m.FindingKind.INFERENCE.value)
                ),
            )
            .order_by(m.Finding.id)
            .all()
        ):
            if self._same_column(existing.field) != column:
                continue
            held = normalise_value(existing.value)
            if not held or not values_agree(existing.value, value):
                continue
            if len(incoming) > len(held) * 1.2:
                return None  # materially more specific: its own claim
            return existing
        return None

    def _retract_unknowns(self, s, field_name: str) -> list[str]:
        """Drop any "could not establish" row for a field now established.

        An unknown is a claim about absence. Once the value is in hand the absence is
        simply untrue, and leaving both rows in place is how a dossier comes to show
        a company number and, underneath it, "no company number found" -- which was
        exactly what a blind test produced. Removed rather than annotated: there is
        no useful reading of a retracted unknown, and the step log keeps the record
        that it happened.
        """
        column = self._same_column(field_name)
        dropped = []
        for row in (
            s.query(m.Finding)
            .filter(
                m.Finding.company_run_id == self.company_run_id,
                m.Finding.kind == m.FindingKind.UNKNOWN.value,
            )
            .all()
        ):
            if self._same_column(row.field) == column:
                dropped.append(row.field)
                s.delete(row)
        return dropped

    # --------------------------------------------------------------- findings

    def record_finding(
        self,
        *,
        field_name: str,
        value: str,
        kind: str,
        evidence_url: str,
        evidence_quote: str | None,
        confidence: float | None = None,
        reason: str | None = None,
    ) -> tuple[int, str | None]:
        if kind not in (m.FindingKind.FACT.value, m.FindingKind.INFERENCE.value):
            raise ValueError(
                f"kind must be 'fact' or 'inference' (use mark_unknown for unknowns), "
                f"got {kind!r}"
            )
        # Checked here, not left to the table's CHECK constraint: that raises
        # IntegrityError, which aborts the run instead of giving the model something
        # it can correct.
        if confidence is not None and not 0.0 <= confidence <= 1.0:
            raise ValueError(
                f"confidence must be between 0.0 and 1.0, got {confidence!r}"
            )
        read_state, warning = self._provenance(evidence_url)

        with session_scope(self.settings) as s:
            if (held := self._already_held(s, field_name, value)) is not None:
                # Same claim, another page. If that page is one we have already
                # cited for it there is genuinely nothing to add; otherwise the new
                # citation goes on the claim that exists.
                cited = [e for e in held.evidence if e.source_url == evidence_url]
                if cited:
                    # Same claim, same page. Usually nothing to add -- but if the
                    # agent was told the citation was unread and has now gone and
                    # opened the page, that is the correction working, and the row
                    # has to stop saying it was never read.
                    upgraded = [
                        e
                        for e in cited
                        if read_state == READ_OPENED and e.read_state != READ_OPENED
                    ]
                    for e in upgraded:
                        e.read_state = READ_OPENED
                        if evidence_quote and not e.quote:
                            e.quote = evidence_quote
                    if upgraded:
                        return held.id, (
                            f"already held as {held.field!r} (finding {held.id}); "
                            "you have now read the page it cites, so it is no longer "
                            "recorded as unread"
                        )
                    raise Duplicate(
                        f"already recorded as {held.field!r} from this same page "
                        f"(finding {held.id}). Nothing to add."
                    )
                s.add(
                    m.Evidence(
                        finding_id=held.id,
                        source_url=evidence_url,
                        source_tier=source_tier(evidence_url, self.company_domain),
                        read_state=read_state,
                        page_title=self.page.title or None,
                        quote=evidence_quote,
                        screenshot_path=self._screenshot_for(evidence_url),
                    )
                )
                hosts = len({urlparse(e.source_url).netloc for e in held.evidence}) + 1
                note = (
                    f"already held as {held.field!r} (finding {held.id}); your source "
                    f"was added to it, which now rests on {hosts} sites"
                )
                return held.id, f"{warning} ({note})" if warning else note
            retracted = self._retract_unknowns(s, field_name)

            finding = m.Finding(
                company_run_id=self.company_run_id,
                branch_id=self.branch_id,
                field=field_name,
                value=value,
                kind=kind,
                confidence=confidence,
                reason=reason,
            )
            s.add(finding)
            s.flush()
            s.add(
                m.Evidence(
                    finding_id=finding.id,
                    source_url=evidence_url,
                    source_tier=source_tier(evidence_url, self.company_domain),
                    read_state=read_state,
                    page_title=self.page.title or None,
                    quote=evidence_quote,
                    screenshot_path=self._screenshot_for(evidence_url),
                )
            )
            if retracted:
                note = (
                    "this is now established, so the earlier "
                    + ", ".join(sorted(set(retracted)))
                    + " unknown was withdrawn"
                )
                warning = f"{warning} ({note})" if warning else note.capitalize() + "."
            return finding.id, warning

    def mark_unknown(self, *, field_name: str, reason: str) -> int:
        with session_scope(self.settings) as s:
            if (held := self._established(s, field_name)) is not None:
                raise Duplicate(
                    f"{field_name!r} is already established as "
                    f"{str(held.value)[:120]!r} (recorded as {held.field!r}, finding "
                    f"{held.id}). An unknown beside it would contradict it."
                )
            finding = m.Finding(
                company_run_id=self.company_run_id,
                field=field_name,
                value=None,
                kind=m.FindingKind.UNKNOWN.value,
                reason=reason,
            )
            s.add(finding)
            s.flush()
            return finding.id

    def _established(self, s, field_name: str) -> m.Finding | None:
        """An existing fact answering the same question, whatever it was called."""
        column = self._same_column(field_name)
        for row in (
            s.query(m.Finding)
            .filter(
                m.Finding.company_run_id == self.company_run_id,
                m.Finding.kind == m.FindingKind.FACT.value,
            )
            .all()
        ):
            if self._same_column(row.field) == column and row.value is not None:
                return row
        return None

    def record_person(
        self,
        *,
        name: str,
        role: str | None,
        seniority: str | None,
        contact: dict | None,
        evidence_url: str,
        evidence_quote: str | None,
    ) -> tuple[int, str | None]:
        read_state, warning = self._provenance(evidence_url)
        with session_scope(self.settings) as s:
            if (held := self._person_already_named(s, name)) is not None:
                # One person, however many branches found them. The officer register
                # and the team page name the same director, and listing them twice
                # makes a three-person company look like a five-person one and leaves
                # the reader deciding which row to write to.
                routes = dict(held.contact or {})
                added = [k for k, v in (contact or {}).items() if v and k not in routes]
                routes.update(
                    {k: v for k, v in (contact or {}).items() if v and k not in routes}
                )
                held.contact = routes or None
                # Keep the fuller statement of the role rather than the first one.
                if role and len(role) > len(held.role or ""):
                    held.role = role
                held.seniority = held.seniority or seniority
                s.add(
                    m.Evidence(
                        person_id=held.id,
                        source_url=evidence_url,
                        source_tier=source_tier(evidence_url, self.company_domain),
                        read_state=read_state,
                        page_title=self.page.title or None,
                        quote=evidence_quote,
                        screenshot_path=self._screenshot_for(evidence_url),
                    )
                )
                note = f"already recorded (person {held.id}); your source was added"
                if added:
                    note += f", and this page added their {', '.join(sorted(added))}"
                return held.id, f"{warning} ({note})" if warning else note

            person = m.Person(
                company_run_id=self.company_run_id,
                branch_id=self.branch_id,
                name=name,
                role=role,
                seniority=seniority,
                contact=contact or None,
            )
            s.add(person)
            s.flush()
            s.add(
                m.Evidence(
                    person_id=person.id,
                    source_url=evidence_url,
                    source_tier=source_tier(evidence_url, self.company_domain),
                    read_state=read_state,
                    page_title=self.page.title or None,
                    quote=evidence_quote,
                    screenshot_path=self._screenshot_for(evidence_url),
                )
            )
            return person.id, warning

    def _person_already_named(self, s, name: str) -> m.Person | None:
        """Someone already recorded for this company under the same name.

        Matched on the name with case, punctuation and middle names set aside, so
        "Alec James Hoffman" from a register and "Alec Hoffman" from the team page
        are recognised as one person. Deliberately not fuzzy beyond that: merging
        two different people would be a worse error than listing one twice.
        """
        def key(value: str) -> tuple[str, ...]:
            cleaned = "".join(
                ch if ch.isalnum() or ch.isspace() else " " for ch in value.lower()
            )
            parts = cleaned.split()
            # First and last only: middle names and initials come and go between
            # sources for the same person.
            return (parts[0], parts[-1]) if len(parts) > 1 else tuple(parts)

        incoming = key(name)
        if not incoming:
            return None
        for existing in (
            s.query(m.Person)
            .filter(m.Person.company_run_id == self.company_run_id)
            .order_by(m.Person.id)
            .all()
        ):
            if key(existing.name) == incoming:
                return existing
        return None

    # ------------------------------------------------------------------ reads

    def snapshot_of_findings(self) -> list[dict]:
        """Everything recorded so far, with provenance. Input to synthesis."""
        with session_scope(self.settings) as s:
            findings = (
                s.query(m.Finding)
                .filter(m.Finding.company_run_id == self.company_run_id)
                .order_by(m.Finding.id)
                .all()
            )
            out = []
            for f in findings:
                out.append(
                    {
                        "field": f.field,
                        "value": f.value,
                        "kind": f.kind,
                        "confidence": f.confidence,
                        "reason": f.reason,
                        "sources": [
                            {"url": e.source_url, "quote": e.quote}
                            for e in f.evidence
                        ],
                    }
                )
            return out

    def snapshot_of_people(self) -> list[dict]:
        with session_scope(self.settings) as s:
            people = (
                s.query(m.Person)
                .filter(m.Person.company_run_id == self.company_run_id)
                .order_by(m.Person.id)
                .all()
            )
            return [
                {
                    "name": p.name,
                    "role": p.role,
                    "seniority": p.seniority,
                    "contact": p.contact,
                    "sources": [
                        {"url": e.source_url, "quote": e.quote} for e in p.evidence
                    ],
                }
                for p in people
            ]

    def note_followup(self, *, entity: str, kind: str, reason: str) -> None:
        """Record an organisation worth researching separately.

        Only organisations. Following up on a named individual would mean building a
        profile of a person beyond what their employer published, which is the thing
        the data-protection rules exist to prevent.
        """
        self.followups.append(
            {"entity": entity.strip(), "kind": kind, "reason": reason.strip()}
        )

    def stats(self) -> dict:
        with session_scope(self.settings) as s:
            findings = (
                s.query(m.Finding)
                .filter(m.Finding.company_run_id == self.company_run_id)
                .all()
            )
            facts = [f for f in findings if f.kind == m.FindingKind.FACT.value]
            sourced = [f for f in facts if f.evidence]
            return {
                "findings": len(findings),
                "facts": len(facts),
                "inferences": sum(
                    1 for f in findings if f.kind == m.FindingKind.INFERENCE.value
                ),
                "unknowns": sum(
                    1 for f in findings if f.kind == m.FindingKind.UNKNOWN.value
                ),
                "evidence_coverage": (len(sourced) / len(facts)) if facts else None,
                "unsourced_claim_warnings": self.unsourced_claims,
                "unread_citations": sum(
                    1
                    for f in findings
                    for e in f.evidence
                    if e.read_state in (READ_SAME_HOST, READ_UNREAD)
                ),
                "steps": self._seq,
            }


def seed_website(settings: Settings, company_run_id: int, domain: str) -> int | None:
    """Fill in ``website`` from the domain the run was given.

    Every other finding comes from an agent reading a page. This one cannot: the rule
    is that a value carries a quote from the page supporting it, and no page anywhere
    says "our website is example.com". The homepage does not state its own address and
    the register does not publish it, so an agent obeying the quote rule has nothing to
    write, and the column came back empty on almost every company while the answer sat
    in the run's own input the whole time.

    So the system fills it, and is open about having done so. The evidence is the first
    page this run actually opened on that host, which is real proof the site resolves
    and belongs to the company, and the quote is left empty rather than invented.
    Nothing is recorded if no page on the domain was ever opened, because then the site
    is exactly what has not been established.

    Does nothing if an agent already answered: a redirect to the company's real site is
    a better answer than the domain that was typed, and should win.
    """
    with session_scope(settings) as s:
        host = (domain or "").strip().lower().removeprefix("www.")
        if not host:
            return None

        for row in s.query(m.Finding).filter(
            m.Finding.company_run_id == company_run_id,
            m.Finding.kind == m.FindingKind.FACT.value,
        ):
            if canonical_field(row.field) == "website" and row.value is not None:
                return None

        opened = (
            s.query(m.Evidence)
            .join(m.Finding, m.Evidence.finding_id == m.Finding.id)
            .filter(
                m.Finding.company_run_id == company_run_id,
                m.Evidence.read_state == READ_OPENED,
            )
            .order_by(m.Evidence.id)
        )
        witness = next(
            (
                e
                for e in opened
                if (urlparse(e.source_url).netloc or "").lower().removeprefix("www.")
                .split(":")[0] == host
            ),
            None,
        )
        if witness is None:
            return None

        finding = m.Finding(
            company_run_id=company_run_id,
            field="website",
            value=f"https://{host}",
            kind=m.FindingKind.FACT.value,
            confidence=1.0,
            reason=(
                "The domain this run was given, confirmed by Scout opening a page on "
                "it. Filled in by Scout rather than read off a page."
            ),
        )
        s.add(finding)
        s.flush()
        s.add(
            m.Evidence(
                finding_id=finding.id,
                source_url=witness.source_url,
                source_tier=source_tier(witness.source_url, host),
                read_state=READ_OPENED,
                page_title=witness.page_title,
                # No quote: the page does not state its own address, and inventing
                # one here would be the exact dishonesty the quote rule prevents.
                quote=None,
            )
        )
        return finding.id
