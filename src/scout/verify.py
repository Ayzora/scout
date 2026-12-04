"""Check recorded quotes against the pages they were taken from.

Scout stores a source URL and a supporting quote for every claim. A model asked for
a source will readily produce a reachable URL attached to a sentence that is not on
it, and that looks correct in the output. Verification uses no model, so it is free
and can run after every research run.

Known limit: content that only exists after an interaction has no URL that reproduces
it, so a quote taken from behind a click comes back as NOT FOUND.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import Enum

from scout.browser.fetcher import http_get
from scout.browser.session import BrowserSession
from scout.config import Settings
from scout.db import models as m
from scout.db.session import session_scope

# Above this, a quote differing only in wording is treated as a paraphrase rather than
# an invention. Chosen to be clearly above the ratio that unrelated prose of similar
# length produces, and tested against both ends in tests/test_verify.py.
PARAPHRASE_RATIO = 0.75

_WS = re.compile(r"\s+")
_REF_MARKER = re.compile(r"\[ref=\d+\]")
_ROLE_TAG = re.compile(r"<[a-z][a-z0-9-]*>")
_HREF_ARROW = re.compile(r"\s*->\s*\S+")
_ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…)\s*")
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_HEADING = re.compile(r"(?m)^\s{0,3}#{1,6}\s*")
_MD_BULLET = re.compile(r"(?m)^\s*[-*+]\s+")
_MD_EMPHASIS = re.compile(r"(\*\*|__|\*|`)")
# Japanese, Chinese and Korean are written without spaces between words.
_CJK = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]"
)
# Typographic variants a page renders one way and a model reproduces another.
_SUBSTITUTIONS = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"',
    "–": "-", "—": "-", "−": "-", "‐": "-", "‑": "-",
    " ": " ", "…": "...", "­": "",
}


class Verdict(str, Enum):
    VERBATIM = "verbatim"
    PARAPHRASE = "paraphrase"
    NOT_FOUND = "not_found"
    UNREACHABLE = "unreachable"
    NO_QUOTE = "no_quote"


def normalise(text: str) -> str:
    """Lower-case, collapse whitespace, and fold typographic and width variants.

    NFKC folds full-width Latin and digits to ASCII, which Japanese pages mix freely:
    ４丁目２番１５号 and 4丁目2番15号 are the same address written two ways.
    """
    for bad, good in _SUBSTITUTIONS.items():
        text = text.replace(bad, good)
    text = unicodedata.normalize("NFKC", text)
    return _WS.sub(" ", text).strip().lower()


def strip_markdown(quote: str) -> str:
    """Reduce Markdown syntax to the words it wraps.

    ``web_fetch`` returns pages as Markdown, so a quote taken that way reads
    ``### Products - [Current accounts](https://...)`` while the browser's rendered
    text has only the words. Removing the syntax compares the prose rather than the
    representation it happened to arrive in. Only syntax goes -- every word survives,
    so this cannot turn an invented quote into a match.
    """
    quote = _MD_LINK.sub(r"\1", quote)
    quote = _MD_HEADING.sub("", quote)
    quote = _MD_BULLET.sub("", quote)
    quote = _MD_EMPHASIS.sub("", quote)
    return quote


def strip_snapshot_artifacts(quote: str) -> str:
    """Remove our own snapshot rendering from a quote.

    The agent quotes what it was shown, and a snapshot line reads
    ``[ref=4] <a> Careers -> /careers.html``. The ref, the role tag and the arrow plus
    href are this program's formatting, not the page's words, so matching them against
    page text would mark a perfectly honest quote as fabricated.
    """
    quote = _REF_MARKER.sub("", quote)
    quote = _ROLE_TAG.sub("", quote)
    quote = _HREF_ARROW.sub("", quote)
    return strip_markdown(quote).strip(" -")


def _segments(quote: str) -> list[str]:
    """Split a quote the agent elided with "..." into the parts it kept.

    An elided quote is still a quote; each surviving run of words has to appear on
    the page, but they need not be adjacent.
    """
    parts = [p.strip() for p in _ELLIPSIS.split(quote)]

    def distinctive(part: str) -> bool:
        # Fragments too short to be distinctive match almost anything. In a script
        # without spaces, length is the only measure of that available.
        if written_without_spaces(part):
            return len(part) >= 6
        return len(part.split()) >= 3

    return [p for p in parts if distinctive(p)] or [quote]


def written_without_spaces(text: str) -> bool:
    """Whether this text is in a script that does not separate words with spaces.

    Japanese is the case that forced this. A Japanese sentence splits into one or two
    "words", so a window measured in words is a window of the whole quote, and the
    scan never aligns: four correct quotes on a Japanese company read as fabricated.
    """
    if not text:
        return False
    return len(_CJK.findall(text)) >= max(4, len(text) // 4)


def best_match_ratio(quote: str, page: str) -> float:
    """Similarity of the quote to the most similar same-length run of page text.

    Comparing against the whole page would wash out a short quote, so this slides a
    window of roughly the quote's length and keeps the best score. The window is
    measured in words, or in characters where the script does not use spaces.
    """
    if written_without_spaces(quote) or written_without_spaces(page):
        return _best_match_by_character(quote, page)

    q_words = quote.split()
    p_words = page.split()
    if not q_words or not p_words:
        return 0.0

    width = len(q_words)
    if width >= len(p_words):
        return SequenceMatcher(None, quote, page).ratio()

    # A quarter of the quote's length keeps the scan cheap without stepping over the
    # best alignment.
    step = max(1, width // 4)
    matcher = SequenceMatcher(None, quote, "", autojunk=False)
    best = 0.0
    for start in range(0, len(p_words) - width + 1, step):
        window = " ".join(p_words[start : start + width])
        matcher.set_seq2(window)
        # real_quick_ratio and quick_ratio are cheap upper bounds; skip windows that
        # cannot beat the best score so far.
        if matcher.real_quick_ratio() <= best or matcher.quick_ratio() <= best:
            continue
        best = max(best, matcher.ratio())
    return best


def _best_match_by_character(quote: str, page: str) -> float:
    """The same sliding scan, stepped in characters rather than words."""
    if not quote or not page:
        return 0.0
    width = len(quote)
    if width >= len(page):
        return SequenceMatcher(None, quote, page).ratio()

    step = max(1, width // 4)
    matcher = SequenceMatcher(None, quote, "", autojunk=False)
    best = 0.0
    for start in range(0, len(page) - width + 1, step):
        matcher.set_seq2(page[start : start + width])
        if matcher.real_quick_ratio() <= best or matcher.quick_ratio() <= best:
            continue
        best = max(best, matcher.ratio())
    return best


def classify(quote: str | None, page_text: str | None) -> tuple[Verdict, float]:
    """Decide how well a quote is supported by a page's text."""
    if not quote or not quote.strip():
        return Verdict.NO_QUOTE, 0.0
    if page_text is None:
        return Verdict.UNREACHABLE, 0.0

    page = normalise(page_text)
    cleaned = strip_snapshot_artifacts(quote)
    if not cleaned.strip():
        return Verdict.NO_QUOTE, 0.0

    # An elided quote passes only if every part it kept is on the page, so the
    # verdict and score come from its weakest segment.
    worst_verdict, worst_ratio = Verdict.VERBATIM, 1.0
    for segment in _segments(cleaned):
        q = normalise(segment)
        if q in page:
            continue
        ratio = best_match_ratio(q, page)
        verdict = (
            Verdict.PARAPHRASE if ratio >= PARAPHRASE_RATIO else Verdict.NOT_FOUND
        )
        if ratio < worst_ratio:
            worst_verdict, worst_ratio = verdict, ratio
    return worst_verdict, worst_ratio


@dataclass
class QuoteCheck:
    company_run_id: int
    domain: str
    field: str
    kind: str
    source_url: str
    quote: str | None
    verdict: Verdict
    ratio: float


@dataclass
class VerifyReport:
    checks: list[QuoteCheck]
    pages_loaded: int
    pages_unreachable: int
    pages_fetched: int = 0

    def counts(self) -> dict[str, int]:
        out = {v.value: 0 for v in Verdict}
        for c in self.checks:
            out[c.verdict.value] += 1
        return out

    @property
    def accuracy(self) -> float | None:
        """Share of quotes found on their cited page, verbatim or paraphrased.

        ``None`` when nothing could be checked, so an empty run reports "no data"
        rather than a perfect or a zero score.
        """
        checkable = [
            c
            for c in self.checks
            if c.verdict
            in (Verdict.VERBATIM, Verdict.PARAPHRASE, Verdict.NOT_FOUND)
        ]
        if not checkable:
            return None
        found = sum(
            1
            for c in checkable
            if c.verdict in (Verdict.VERBATIM, Verdict.PARAPHRASE)
        )
        return found / len(checkable)


def _evidence_rows(settings: Settings, run_id: int) -> list[tuple]:
    """(company_run_id, domain, field, kind, source_url, quote) for a run."""
    with session_scope(settings) as s:
        rows = (
            s.query(
                m.CompanyRun.id,
                m.Company.domain,
                m.Finding.field,
                m.Finding.kind,
                m.Evidence.source_url,
                m.Evidence.quote,
            )
            .select_from(m.Run)
            .join(m.CompanyRun, m.CompanyRun.run_id == m.Run.id)
            .join(m.Company, m.Company.id == m.CompanyRun.company_id)
            .join(m.Finding, m.Finding.company_run_id == m.CompanyRun.id)
            .join(m.Evidence, m.Evidence.finding_id == m.Finding.id)
            .filter(m.Run.id == run_id)
            .filter(m.Finding.kind != m.FindingKind.UNKNOWN.value)
            .all()
        )
        return [tuple(r) for r in rows]


def _best(quote: str | None, texts: list[str | None]) -> tuple[Verdict, float]:
    """The kindest verdict any faithful rendering of the page supports.

    A page has more than one honest text. The agent now reads most pages over plain
    HTTP and the browser renders others, and the two differ: markup that becomes
    visible text in one is dropped by the other, and element boundaries fall in
    different places. Checking a quote against only one of them marks correct claims
    as fabricated.

    Taking the best cannot launder an invention. Both texts are the real page, so a
    sentence absent from both is still absent.
    """
    best: tuple[Verdict, float] | None = None
    for text in texts:
        verdict, ratio = classify(quote, text)
        if verdict in (Verdict.NO_QUOTE, Verdict.UNREACHABLE):
            best = best or (verdict, ratio)
            continue
        if best is None or ratio > best[1] or best[0] in (
            Verdict.NO_QUOTE, Verdict.UNREACHABLE
        ):
            best = (verdict, ratio)
        if verdict is Verdict.VERBATIM:
            break
    return best or (Verdict.UNREACHABLE, 0.0)


def verify_run(
    settings: Settings,
    run_id: int,
    *,
    session: BrowserSession | None = None,
    on_page=None,
) -> VerifyReport:
    """Re-read every cited page in a run and check the quotes against it.

    Each page is fetched over plain HTTP first, which is how most of them were read in
    the first place and costs a fraction of a browser load. The browser is used only
    for the pages where something did not match -- a JavaScript page, or a quote whose
    wording depends on how the text was extracted. That is the same escalation rule
    the research engine follows, and holding verification to a different one is what
    produced the mismatch this exists to remove.
    """
    rows = _evidence_rows(settings, run_id)
    by_url: dict[str, list[tuple]] = {}
    for row in rows:
        by_url.setdefault(row[4], []).append(row)

    checks: list[QuoteCheck] = []
    fetched = loaded = unreachable = 0

    def browser_text(browser: BrowserSession | None, url: str) -> str | None:
        nonlocal loaded
        if browser is None:
            return None
        result = browser.goto(url)
        if result.view.blocked or result.view.text.startswith(
            ("Navigation failed", "Navigation refused")
        ):
            return None
        loaded += 1
        return browser.full_text()

    def run_with(browser: BrowserSession | None) -> None:
        nonlocal fetched, unreachable
        for url, group in by_url.items():
            texts: list[str | None] = []
            if url:
                direct = http_get(url, timeout=settings.page_timeout_ms / 1000)
                if direct.ok and direct.text:
                    texts.append(direct.text)
                    fetched += 1

            pending = list(group)
            results: dict[int, tuple[Verdict, float]] = {}
            for index, row in enumerate(pending):
                results[index] = _best(row[5], texts) if texts else (
                    Verdict.UNREACHABLE, 0.0
                )

            # Only the quotes the fetched text could not account for are worth a
            # browser load, and one load settles all of them.
            if url and any(
                v[0] not in (Verdict.VERBATIM, Verdict.PARAPHRASE, Verdict.NO_QUOTE)
                for v in results.values()
            ):
                rendered = browser_text(browser, url)
                if rendered is not None:
                    texts.append(rendered)
                    for index, row in enumerate(pending):
                        if results[index][0] in (Verdict.VERBATIM, Verdict.NO_QUOTE):
                            continue
                        results[index] = _best(row[5], texts)

            reachable = bool(texts)
            if not reachable and url:
                unreachable += 1
            if on_page is not None:
                on_page(url, reachable)

            for index, (cr_id, domain, field, kind, source_url, quote) in enumerate(
                pending
            ):
                verdict, ratio = results[index]
                checks.append(
                    QuoteCheck(
                        company_run_id=cr_id,
                        domain=domain,
                        field=field,
                        kind=kind,
                        source_url=source_url,
                        quote=quote,
                        verdict=verdict,
                        ratio=ratio,
                    )
                )

    if session is not None:
        run_with(session)
    else:
        # Opened lazily: a run whose pages all answer over HTTP never launches one.
        with BrowserSession(
            screenshot_dir=settings.screenshot_dir,
            headed=False,
            timeout_ms=settings.page_timeout_ms,
            # Verification re-reads pages the run already read. Holding it to a
            # stricter rule than the run would report its own evidence unreachable.
            respect_robots=settings.respect_robots,
            # Signed out on purpose, and no robots exemption: this answers "could a
            # reader of this dossier open the page?", so it has to ask as a reader
            # and not as the account the run was signed in to. A page that needed a
            # sign-in is reported unreachable, which is the true answer.
            storage_state=None,
        ) as browser:
            run_with(browser)

    return VerifyReport(
        checks=checks,
        pages_loaded=loaded,
        pages_unreachable=unreachable,
        pages_fetched=fetched,
    )


def save_report(settings: Settings, report: VerifyReport, duration_s: float | None = None) -> int:
    """Store a verification, one row per company run it covered.

    Written after the fact rather than during, so a check that is interrupted stores
    nothing instead of a partial score that would read as a real one.
    """
    by_company: dict[int, list[QuoteCheck]] = {}
    for check in report.checks:
        by_company.setdefault(check.company_run_id, []).append(check)

    written = 0
    with session_scope(settings) as s:
        for company_run_id, checks in by_company.items():
            part = VerifyReport(
                checks=checks,
                pages_loaded=report.pages_loaded,
                pages_unreachable=report.pages_unreachable,
                pages_fetched=report.pages_fetched,
            )
            counts = part.counts()
            s.add(
                m.Verification(
                    company_run_id=company_run_id,
                    verbatim=counts[Verdict.VERBATIM.value],
                    paraphrase=counts[Verdict.PARAPHRASE.value],
                    not_found=counts[Verdict.NOT_FOUND.value],
                    no_quote=counts[Verdict.NO_QUOTE.value],
                    unreachable=counts[Verdict.UNREACHABLE.value],
                    accuracy=part.accuracy,
                    duration_s=duration_s,
                    # Only the rows a reader would want to chase: everything that did
                    # not come back clean, with enough to find it again. Storing all
                    # of them would make the column a copy of the evidence table.
                    checks=[
                        {
                            "field": c.field,
                            "verdict": c.verdict.value,
                            "ratio": round(c.ratio, 3),
                            "url": c.source_url,
                            "quote": (c.quote or "")[:300],
                        }
                        for c in checks
                        if c.verdict is not Verdict.VERBATIM
                    ],
                )
            )
            written += 1
    return written
