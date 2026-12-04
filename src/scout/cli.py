"""Scout command line."""

from __future__ import annotations

import csv as csv_module
import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from scout.agent.prompts import FIELD_PRESETS, resolve_fields
from dataclasses import replace

from scout.config import VALID_DEPTHS, load_settings
from scout.db.session import init_db, schema_is_current
from scout.agent.pricing import format_usd
from scout.export import export_run_csv

app = typer.Typer(
    add_completion=False,
    help="Autonomous web research and lead enrichment agent.",
    no_args_is_help=True,
)
console = Console()


def _client():
    """Build the API client, with a clear message if no key is configured."""
    from anthropic import Anthropic

    settings = load_settings()
    if settings.api_key() is None:
        console.print(
            "[bold red]No Anthropic API key found.[/bold red]\n\n"
            "Scout uses your own key and you pay your own usage. Set it with:\n"
            "  cp .env.example .env    then edit ANTHROPIC_API_KEY\n"
            "or export it:\n"
            "  export ANTHROPIC_API_KEY=sk-ant-...\n"
        )
        raise typer.Exit(code=2)
    return Anthropic(api_key=settings.api_key())


@app.command()
def init() -> None:
    """Create the local database and data directories."""
    settings = load_settings()
    path = init_db(settings)
    console.print(f"[green]Database ready[/green] at {path}")
    console.print(f"Screenshots will be written to {settings.screenshot_dir}")
    ok, message = schema_is_current(settings)
    if not ok:
        console.print(f"\n[yellow]Schema out of date:[/yellow] {message}")


@app.command()
def doctor() -> None:
    """Check the install: Python, the browser, the key, the database."""
    import shutil
    import sys

    settings = load_settings()
    checks: list[tuple[bool, str, str]] = []

    checks.append(
        (
            sys.version_info >= (3, 12),
            f"Python {sys.version_info.major}.{sys.version_info.minor}",
            "Scout needs 3.12. `uv sync` installs it without touching system Python.",
        )
    )

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            path = p.chromium.executable_path
        has_browser = bool(path) and Path(path).exists()
    except Exception:
        has_browser = False
    checks.append(
        (
            has_browser,
            "Chromium for Playwright",
            "Install it with: uv run playwright install chromium",
        )
    )

    checks.append(
        (
            bool(settings.api_key()),
            "Anthropic API key",
            "Add ANTHROPIC_API_KEY to .env. Nothing that costs money runs without it.",
        )
    )

    db_exists = settings.db_path.exists()
    checks.append(
        (db_exists, f"Database at {settings.db_path}", "Create it with: scout init")
    )
    if db_exists:
        ok, message = schema_is_current(settings)
        checks.append((ok, "Database schema up to date", message or ""))

    try:
        import uvicorn  # noqa: F401

        checks.append((True, "Dashboard dependencies", ""))
    except ImportError:
        checks.append((False, "Dashboard dependencies", "Install with: uv sync"))

    checks.append(
        (
            shutil.which("uv") is not None,
            "uv on PATH",
            "Not required once installed, but every command in the README uses it.",
        )
    )

    console.print()
    for ok, label, remedy in checks:
        mark = "[green]ok  [/green]" if ok else "[red]need[/red]"
        console.print(f"  {mark}  {label}")
        if not ok and remedy:
            console.print(f"        [dim]{remedy}[/dim]")

    failed = [c for c in checks if not c[0]]
    console.print()
    if failed:
        console.print(f"  [yellow]{len(failed)} thing(s) to fix.[/yellow]\n")
        raise typer.Exit(code=1)
    console.print("  [green]Ready.[/green]  Try: scout serve\n")


@app.command()
def config() -> None:
    """Show the resolved configuration."""
    settings = load_settings()
    table = Table(show_header=False, box=None)
    table.add_row("engine", settings.engine)
    table.add_row(
        "depth",
        f"{settings.depth} "
        f"({settings.depth_profile.max_branches} branches, "
        f"{settings.depth_profile.max_children} follow-ups)",
    )
    table.add_row("model", settings.model)
    table.add_row("synthesis model", settings.synthesis_model)
    table.add_row("effort", settings.effort)
    table.add_row("default fields", ", ".join(FIELD_PRESETS["core"]))
    table.add_row("task budget (tokens)", str(settings.task_budget_tokens))
    table.add_row("max steps per company", str(settings.max_steps))
    table.add_row("headed browser", str(settings.headed))
    table.add_row(
        "respect robots.txt",
        "True" if settings.respect_robots else "[yellow]False[/yellow]",
    )
    table.add_row("context editing", str(settings.context_editing))
    table.add_row("page timeout (ms)", str(settings.page_timeout_ms))
    table.add_row("data dir", str(settings.data_dir))
    table.add_row(
        "API key", "set" if settings.api_key() else "[red]not set[/red]"
    )
    console.print(table)


@app.command()
def research(
    domain: list[str] = typer.Option(
        None, "--domain", "-d", help="Company domain. Repeatable."
    ),
    csv_path: Path = typer.Option(
        None, "--csv", help="CSV with a 'domain' column (optional 'name')."
    ),
    objectives: str = typer.Option(
        None, "--objectives", "-o", help="What you want to learn about each company."
    ),
    depth: str = typer.Option(
        None,
        "--depth",
        help=(
            "shallow | standard | deep. How many separate branches to research. "
            "Depth is branches, not a bigger budget for one conversation."
        ),
    ),
    fields: str = typer.Option(
        None,
        "--fields",
        help=(
            "Fields to populate: a preset (core, contacts, full) or a comma-separated "
            "list. "
            "Defaults to core -- let --objectives drive anything beyond it."
        ),
    ),
    country: str = typer.Option(
        None,
        "--country",
        help=(
            "Which country's company register to ask, as a code or a name "
            "(gb, fr, us, Germany). Left unset it is taken from the domain, and a "
            "generic domain falls back to the UK. `scout registers` lists them."
        ),
    ),
    icp: str = typer.Option(
        None, "--icp", help="Ideal customer profile as a JSON object."
    ),
    label: str = typer.Option(None, "--label", help="A name for this run."),
    exploratory: bool = typer.Option(
        False,
        "--exploratory",
        help="Research with no stated goal. Produces a description, not a verdict.",
    ),
) -> None:
    """Research one or more companies."""
    from scout.agent.loop import create_run, finish_run, research_company

    settings = load_settings()
    if depth is not None:
        if depth not in VALID_DEPTHS:
            console.print(
                f"[red]--depth must be one of {', '.join(VALID_DEPTHS)}.[/red]"
            )
            raise typer.Exit(code=2)
        settings = replace(settings, depth=depth)
    if country is not None:
        from scout import jurisdictions

        code = jurisdictions.normalise(country)
        if code is None:
            known = ", ".join(sorted(jurisdictions.JURISDICTIONS))
            console.print(
                f"[red]No register configured for {country!r}.[/red] "
                f"Known: {known}. Leave --country off to use the domain."
            )
            raise typer.Exit(code=2)
        settings = replace(settings, country=code)
    init_db(settings)

    # Checked before anything is spent: a stale schema otherwise surfaces as a missing
    # column partway through a paid run.
    ok, message = schema_is_current(settings)
    if not ok:
        console.print(f"[bold red]Database schema out of date.[/bold red]\n{message}")
        raise typer.Exit(code=2)

    targets: list[tuple[str, str | None]] = [(d, None) for d in (domain or [])]
    if csv_path is not None:
        targets.extend(_read_csv(csv_path))
    if not targets:
        console.print("[red]Give at least one --domain or a --csv file.[/red]")
        raise typer.Exit(code=2)

    requested_fields = resolve_fields(fields)
    icp_dict = json.loads(icp) if icp else None

    # A run with no goal has no way to prefer one fact over another, so it spends its
    # budget on whatever it meets first. That is how a run came back with thirteen
    # overlapping service descriptions and nobody who works there. The planner is
    # handed "None given" in that case, which is a instruction to be aimless.
    if not objectives and not icp_dict and not exploratory:
        console.print(
            "[red]This run has no goal.[/red] Scout would research whatever it "
            "happened to find first.\n\n"
            "Give it a direction with either:\n"
            "  [cyan]--objectives[/cyan]  what you want to learn, in your own words\n"
            "  [cyan]--icp[/cyan]         who you are looking for, as JSON. This "
            "also scores each company\n\n"
            "Example:\n"
            "  scout research -d acme.com \\\n"
            "    --objectives \"who runs it, how big, and what changed recently\" \\\n"
            "    --icp '{\"sector\": \"UK healthcare\", \"size\": \"1000+ staff\"}'\n\n"
            "Or pass [cyan]--exploratory[/cyan] to research without one anyway."
        )
        raise typer.Exit(code=2)

    if exploratory and not objectives and not icp_dict:
        console.print(
            "[yellow]No goal given.[/yellow] Expect a description rather than a "
            "verdict, and no qualification score.\n"
        )

    client = _client()
    run_id = create_run(
        settings,
        label=label,
        objectives=objectives,
        requested_fields=requested_fields,
        icp=icp_dict,
    )
    console.print(
        f"[bold]Run {run_id}[/bold]: {len(targets)} companies, "
        f"{settings.engine} engine, {settings.depth} depth, "
        f"model {settings.model} at effort {settings.effort}\n"
    )

    results = []
    for index, (dom, name) in enumerate(targets, start=1):
        console.print(f"[cyan]({index}/{len(targets)}) {dom}[/cyan]")
        result = research_company(
            client=client,
            settings=settings,
            run_id=run_id,
            domain=dom,
            name=name,
            objectives=objectives,
            requested_fields=requested_fields,
            icp=icp_dict,
            on_branch=lambda phase, branch, depth: (
                console.print(
                    f"    {'  ' * (depth - 1)}[dim]-> {branch.name.value}: "
                    f"{branch.question[:70]}[/dim]"
                )
                if phase == "start"
                else None
            ),
        )
        results.append(result)
        if result.error:
            console.print(f"  [red]{result.error}[/red]")
        else:
            stats = result.stats
            console.print(
                f"  {stats.get('facts', 0)} facts, "
                f"{stats.get('inferences', 0)} inferences, "
                f"{stats.get('unknowns', 0)} unknowns in "
                f"{result.duration_s:.0f}s"
                + (
                    f", {format_usd(result.cost_usd)}"
                    if result.cost_usd is not None
                    else ""
                )
            )
            merged = result.merge
            if merged is not None:
                ms = merged.stats()
                rate = ms.get("corroboration_rate")
                console.print(
                    f"  [dim]{ms['corroborated']} corroborated, "
                    f"{ms['single_sourced']} single-sourced"
                    + (f", {rate:.0%} of facts" if rate is not None else "")
                    + "[/dim]"
                )
                for conflict in merged.conflicts:
                    console.print(f"  [yellow]conflict[/yellow] {conflict.describe()}")

            usage = result.usage or {}
            research = usage.get("research_cost_usd")
            synth = usage.get("synthesis_cost_usd")
            if research is not None and synth is not None:
                console.print(
                    f"  [dim]{usage.get('branch_count', 0)} branches · "
                    f"{usage.get('turns', 0)} turns · "
                    f"research ${research:.3f} · synthesis ${synth:.3f} · "
                    f"{usage.get('web_searches', 0)} web searches[/dim]"
                )

    finish_run(settings, run_id)
    _print_summary(results)
    console.print(
        f"\nExport with: [bold]scout export --run {run_id} -o results.csv[/bold]"
    )


@app.command()
def connect(
    site: str = typer.Argument(
        ..., help="Which site to sign in to. `scout connections` lists them."
    ),
    minutes: int = typer.Option(
        5, "--minutes", help="How long to leave the sign-in window open."
    ),
) -> None:
    """Sign in to a site so Scout can read it as you.

    Opens a window, you sign in by hand, and Scout keeps the resulting cookie for
    thirty days. Your password is never typed into Scout and never stored by it.
    """
    from scout.browser import connections as conn

    settings = load_settings()
    if site not in conn.CONNECTORS:
        console.print(
            f"[red]No connector named {site!r}.[/red] "
            f"Known: {', '.join(conn.CONNECTORS)}."
        )
        raise typer.Exit(code=2)

    connector = conn.CONNECTORS[site]
    console.print(
        f"Opening {connector.label}. Sign in in the window that appears; "
        f"this waits up to {minutes} minutes."
    )
    try:
        state = conn.connect(
            settings,
            site,
            timeout_s=max(60, minutes * 60),
            on_status=lambda m: console.print(f"  [dim]{m}[/dim]"),
        )
    except conn.SignInTimeout as exc:
        console.print(f"[yellow]{exc}.[/yellow] Nothing was saved.")
        raise typer.Exit(code=1) from None
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from None

    console.print(
        f"[green]{connector.label} connected.[/green] "
        f"Valid for {state['days_left']} days, until {state['expires_at'][:10]}.\n"
        f"[dim]Scout reads at most {conn.MAX_PAGES_PER_RUN} pages there per run, and "
        f"`scout verify` re-reads signed out, so those pages report as unreachable "
        f"there. That is correct: your reader cannot open them either.[/dim]"
    )


@app.command()
def connections() -> None:
    """Show which sites Scout is signed in to, and for how much longer."""
    from scout.browser import connections as conn

    settings = load_settings()
    table = Table("site", "state", "expires", "what it adds")
    for name in conn.CONNECTORS:
        st = conn.status(settings, name)
        if st["connected"]:
            state = f"[green]connected[/green]"
            expires = f"{st['days_left']} days ({st['expires_at'][:10]})"
        elif st["expired"]:
            state = "[yellow]expired[/yellow]"
            expires = f"ended {st['expires_at'][:10]}"
        else:
            state = "[dim]not connected[/dim]"
            expires = ""
        table.add_row(st["label"], state, expires, st["reason"])
    console.print(table)
    console.print(
        f"[dim]Sessions last {conn.SESSION_TTL_DAYS} days. "
        f"`scout connect <site>` to sign in, `scout disconnect <site>` to forget."
        f"[/dim]"
    )


@app.command()
def disconnect(
    site: str = typer.Argument(..., help="Which site to forget."),
) -> None:
    """Forget a saved session. The site still has one; this deletes Scout's copy."""
    from scout.browser import connections as conn

    settings = load_settings()
    if site not in conn.CONNECTORS:
        console.print(f"[red]No connector named {site!r}.[/red]")
        raise typer.Exit(code=2)
    if conn.forget(settings, site):
        console.print(f"Forgot the {conn.CONNECTORS[site].label} session.")
    else:
        console.print(f"No {conn.CONNECTORS[site].label} session was saved.")


@app.command()
def registers() -> None:
    """List the company registers Scout knows, and what each one publishes."""
    from scout import jurisdictions

    table = Table("code", "country", "register", "directors", "access")
    for row in jurisdictions.choices():
        table.add_row(
            row["code"],
            row["country"],
            row["register"],
            "free" if row["officers_public"] else "[dim]not free[/dim]",
            "[green]direct[/green]" if row["api"] else "read the page",
        )
    console.print()
    console.print(table)
    console.print(
        "\n[dim]Left unset, the country comes from the domain: a .co.uk goes to "
        "Companies House, a .fr to the French register. A .com says nothing about "
        "where a company is registered, so set --country when you know it.[/dim]"
    )


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Interface to bind."),
    port: int = typer.Option(8000, "--port", "-p"),
    reload: bool = typer.Option(False, "--reload", help="Restart on code changes."),
) -> None:
    """Open the dashboard: runs, profiles, evidence and the agent's trace."""
    try:
        import uvicorn
    except ImportError:
        console.print(
            "[red]The dashboard needs uvicorn.[/red] Install it with:\n"
            "  uv sync    [dim]or[/dim]    pip install 'scout[serve]'"
        )
        raise typer.Exit(code=1) from None

    settings = load_settings()
    init_db(settings)
    ok, message = schema_is_current(settings)
    if not ok:
        console.print(f"[yellow]{message}[/yellow]")

    console.print(
        f"\n  [bold]Scout[/bold]  http://{host}:{port}\n"
        f"  [dim]{settings.db_path}[/dim]\n"
    )
    uvicorn.run(
        "scout.api.app:create_app",
        host=host,
        port=port,
        reload=reload,
        factory=True,
        log_level="warning",
    )


@app.command()
def archive(
    run: list[int] = typer.Option(..., "--run", help="Run id. Repeat for several."),
    restore: bool = typer.Option(False, "--restore", help="Put them back instead."),
) -> None:
    """Archive runs, or put archived ones back.

    Archiving takes a run out of the dashboard's list and removes nothing: the findings,
    quotes and screenshots stay exactly where they are.
    """
    from scout.db.runs import archive_runs, restore_runs

    settings = load_settings()
    result = (restore_runs if restore else archive_runs)(settings, run)
    verb = "Restored" if restore else "Archived"
    if result.runs:
        console.print(f"[green]{verb} {len(result.runs)} run(s)[/green]: "
                      + ", ".join(str(i) for i in result.runs))
    for run_id, why in result.refused.items():
        console.print(f"[yellow]Skipped run {run_id}[/yellow]: {why}")
    if result.missing:
        console.print("[yellow]No such run[/yellow]: "
                      + ", ".join(str(i) for i in result.missing))


@app.command()
def delete(
    run: list[int] = typer.Option(..., "--run", help="Run id. Repeat for several."),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation."),
) -> None:
    """Delete runs and everything recorded under them. This cannot be undone.

    Naming run ids here is the deliberate act that the dashboard gets from its archive,
    so this does not require archiving first -- but it does ask, once, unless told not
    to. Use `scout archive` if what you want is the run off the list.
    """
    from scout.db.runs import delete_runs

    settings = load_settings()
    if not yes:
        ids = ", ".join(str(i) for i in run)
        console.print(
            f"[yellow]About to permanently delete run(s) {ids}[/yellow], with every "
            "finding, quote, person and screenshot recorded under them."
        )
        if not typer.confirm("Delete them?"):
            console.print("Nothing deleted.")
            raise typer.Exit(0)

    result = delete_runs(settings, run, only_archived=False)
    if result.runs:
        console.print(
            f"[green]Deleted {len(result.runs)} run(s)[/green]: "
            f"{result.company_runs} company runs, {result.findings} findings, "
            f"{result.people} people, {result.steps} steps."
        )
    for run_id, why in result.refused.items():
        console.print(f"[yellow]Skipped run {run_id}[/yellow]: {why}")
    if result.missing:
        console.print("[yellow]No such run[/yellow]: "
                      + ", ".join(str(i) for i in result.missing))


@app.command()
def export(
    run: int = typer.Option(..., "--run", help="Run id to export."),
    out: Path = typer.Option(None, "--out", "-o", help="Where to write it."),
    fmt: str = typer.Option(
        None,
        "--format",
        "-f",
        help="csv, xlsx, json or md. Taken from the filename when not given.",
    ),
) -> None:
    """Export a run: csv for a CRM, xlsx to read, json to parse, md to send.

    The format follows the filename, so ``-o dossier.xlsx`` needs nothing else.
    """
    from scout.export import (
        export_run_json,
        export_run_markdown,
        export_run_xlsx,
    )

    writers = {
        "csv": (export_run_csv, "rows"),
        "xlsx": (export_run_xlsx, "company profiles"),
        "json": (export_run_json, "company profiles"),
        "md": (export_run_markdown, "company profiles"),
    }
    aliases = {"markdown": "md", "excel": "xlsx", "xls": "xlsx"}

    chosen = (fmt or (out.suffix.lstrip(".") if out else "") or "csv").lower()
    chosen = aliases.get(chosen, chosen)
    if chosen not in writers:
        console.print(
            f"[red]Unknown format {chosen!r}.[/red] "
            f"Choose one of: {', '.join(writers)}."
        )
        raise typer.Exit(2)

    out = out or Path(f"run-{run}.{chosen}")
    writer, unit = writers[chosen]
    settings = load_settings()
    written = writer(settings, run, out)
    console.print(f"[green]Wrote {written} {unit}[/green] to {out}")


@app.command()
def verify(
    run: int = typer.Option(..., "--run", help="Run id to verify."),
    show_all: bool = typer.Option(
        False, "--all", help="List every quote, not just the ones that failed."
    ),
) -> None:
    """Check each recorded quote against the page it was taken from.

    Uses no model and costs nothing: it reopens the cited pages in the browser and
    matches the text. Run it after any research run.
    """
    import time

    from scout.verify import Verdict, save_report, verify_run

    settings = load_settings()
    console.print(f"Verifying run {run}: reopening each cited page...\n")

    started = time.monotonic()
    report = verify_run(
        settings,
        run,
        on_page=lambda url, ok: console.print(
            f"  [{'green' if ok else 'red'}]{'read' if ok else 'failed'}[/] {url}"
        ),
    )
    # Stored as well as printed, so the dashboard can show the score instead of
    # telling people to run this command and take the result on trust.
    if report.checks:
        save_report(settings, report, duration_s=time.monotonic() - started)

    if not report.checks:
        console.print(
            f"\n[yellow]No quotes to check in run {run}.[/yellow] "
            "Either it recorded nothing, or every finding was an explicit unknown."
        )
        return

    counts = report.counts()
    failed = [
        c
        for c in report.checks
        if c.verdict in (Verdict.NOT_FOUND, Verdict.NO_QUOTE)
    ]

    rows = report.checks if show_all else failed
    if rows:
        table = Table("domain", "field", "verdict", "match", "quote", "source")
        for c in rows:
            colour = {
                Verdict.VERBATIM: "green",
                Verdict.PARAPHRASE: "yellow",
                Verdict.NOT_FOUND: "red",
                Verdict.NO_QUOTE: "red",
                Verdict.UNREACHABLE: "dim",
            }[c.verdict]
            table.add_row(
                c.domain,
                c.field,
                f"[{colour}]{c.verdict.value}[/{colour}]",
                f"{c.ratio:.0%}",
                (c.quote or "(none)")[:60],
                (c.source_url or "")[:50],
            )
        console.print()
        console.print(table)

    console.print()
    console.print(
        f"verbatim {counts['verbatim']} · paraphrase {counts['paraphrase']} · "
        f"not found [bold red]{counts['not_found']}[/bold red] · "
        f"no quote {counts['no_quote']} · unreachable {counts['unreachable']}"
    )
    if report.accuracy is not None:
        colour = (
            "green"
            if report.accuracy >= 0.95
            else "yellow"
            if report.accuracy >= 0.8
            else "red"
        )
        console.print(
            f"extraction accuracy: [{colour}]{report.accuracy:.0%}[/{colour}] "
            f"of checkable quotes found on their cited page"
        )
    if counts["unreachable"]:
        console.print(
            "[dim]Unreachable pages are not counted either way.[/dim]"
        )
    if counts["not_found"]:
        console.print(
            "[dim]A quote can also read as not found when it came from content "
            "behind a click, which reloading the URL cannot reproduce. Check the "
            "screenshot for those before treating them as errors.[/dim]"
        )


@app.command()
def show(
    company_run: int = typer.Option(..., "--company-run", help="CompanyRun id."),
) -> None:
    """Print one company's findings with their sources."""
    from scout.db import models as m
    from scout.db.session import session_scope

    settings = load_settings()
    with session_scope(settings) as s:
        cr = s.get(m.CompanyRun, company_run)
        if cr is None:
            console.print(f"[red]No company run {company_run}.[/red]")
            raise typer.Exit(code=1)

        console.print(f"\n[bold]{cr.company.name or cr.company.domain}[/bold]")
        if cr.summary:
            console.print(cr.summary + "\n")

        _print_qualification(cr.qualification)

        _print_profile(cr)

        table = Table("field", "kind", "value", "source")
        for f in cr.findings:
            table.add_row(
                f.field,
                f.kind,
                (str(f.value) if f.value is not None else f.reason or "")[:60],
                (f.evidence[0].source_url if f.evidence else ""),
            )
        console.print(table)

        if cr.people:
            people = Table("name", "role", "contact", "source")
            for p in cr.people:
                people.add_row(
                    p.name,
                    p.role or "",
                    json.dumps(p.contact) if p.contact else "",
                    p.evidence[0].source_url if p.evidence else "",
                )
            console.print(people)

    _print_branch_tree(settings, company_run)
    _print_assessment(settings, company_run, cr.company.domain)


def _print_profile(cr) -> None:
    """The row this company would export as: fixed columns, same every time.

    Printed before the raw findings because this is the answer; the findings are the
    working. A column with no value is shown as missing rather than left out, so a gap
    reads as a gap instead of as an absence of interest.
    """
    from scout.export import _finding_rows
    from scout.profile import CORE_COLUMNS, build_profile, tier_label

    profile = build_profile(_finding_rows(cr.findings), cr.company.domain)

    table = Table("field", "value", "source", "", title=None, show_lines=False)
    for name, cell in profile.cells.items():
        core = name in CORE_COLUMNS
        if not cell.filled and not core:
            continue
        label = f"[bold]{name}[/bold]" if core else name
        if not cell.filled:
            table.add_row(label, "[dim]missing[/dim]", "", "")
            continue
        mark = "[green]✓[/green]" if cell.corroborated else ""
        table.add_row(
            label,
            cell.as_text()[:70],
            f"{tier_label(cell.tier)} · {len(cell.sources)}",
            mark,
        )
    console.print(table)
    console.print(
        f"  core coverage [bold]{profile.coverage():.0%}[/bold]"
        + (f" · missing: {', '.join(profile.missing())}" if profile.missing() else "")
        + (f" · {len(profile.extras)} finding(s) outside the schema"
           if profile.extras else "")
        + "   [dim](✓ = two independent sources, one of them primary)[/dim]\n"
    )


_TIER_COLOUR = {
    "strong": "green",
    "moderate": "yellow",
    "weak": "red",
    "unqualified": "red",
}


def _print_qualification(qualification) -> None:
    """The verdict, when a run was given an ICP to judge against.

    Without one there is nothing to score, and the run produces a description. Saying
    so is better than printing a blank section the reader has to interpret.
    """
    if qualification is None:
        console.print(
            "[dim]No qualification: this run was given no ICP, so nothing was "
            "scored. Pass --icp to get a verdict.[/dim]\n"
        )
        return

    colour = _TIER_COLOUR.get((qualification.tier or "").lower(), "white")
    score = (
        f"{qualification.score:.0f}/100" if qualification.score is not None else "-"
    )
    console.print(
        f"[bold]Fit:[/bold] [{colour}]{(qualification.tier or 'unknown').upper()}"
        f"[/{colour}]  {score}"
    )
    if qualification.rationale:
        console.print(f"  {qualification.rationale}")

    match = qualification.icp_match or {}
    for label, key, colour in (
        ("matched", "matched", "green"),
        ("missed", "missed", "red"),
    ):
        values = match.get(key) or []
        if values:
            console.print(f"  [{colour}]{label}[/{colour}]: " + "; ".join(values))
    console.print()


def _print_branch_tree(settings, company_run_id: int) -> None:
    """How the research was split up, and what each part cost."""
    from scout.agent.branches import branch_rows

    rows = branch_rows(settings, company_run_id)
    if not rows:
        return

    console.print("\n[bold]Branches[/bold]")
    by_parent: dict = {}
    for row in rows:
        by_parent.setdefault(row["parent_branch_id"], []).append(row)

    def render(parent, indent: int) -> None:
        for row in by_parent.get(parent, []):
            colour = {"done": "green", "failed": "red", "blocked": "yellow"}.get(
                row["status"], "white"
            )
            cost = format_usd(row["cost_usd"])
            secs = f"{row['duration_s']:.0f}s" if row["duration_s"] else "-"
            console.print(
                f"{'  ' * indent}[{colour}]{row['name']}[/{colour}] "
                f"[dim]{cost} · {secs}[/dim]"
            )
            if row["question"]:
                console.print(f"{'  ' * indent}  [dim]{row['question'][:88]}[/dim]")
            if row["error"]:
                console.print(f"{'  ' * indent}  [red]{row['error'][:88]}[/red]")
            render(row["id"], indent + 1)

    render(None, 1)


def _print_assessment(settings, company_run_id: int, domain: str | None = None) -> None:
    """What is corroborated, what rests on one source, and what disagrees."""
    from scout.agent.loop import read_findings
    from scout.agent.merge import merge_findings
    from scout.agent.sources import tier_name

    rows = read_findings(settings, company_run_id)
    if not rows:
        return
    merged = merge_findings(rows, company_domain=domain)
    stats = merged.stats()

    console.print("\n[bold]Assessment[/bold]")
    rate = stats.get("corroboration_rate")
    console.print(
        f"  {stats['corroborated']} corroborated · "
        f"{stats['single_sourced']} single-sourced"
        + (f" · {rate:.0%} of facts corroborated" if rate is not None else "")
    )

    if merged.conflicts:
        console.print("\n[bold yellow]Sources disagree[/bold yellow]")
        for conflict in merged.conflicts:
            console.print(f"  {conflict.describe()}")

    best = [c for c in merged.corroborated][:8]
    if best:
        table = Table("field", "value", "sources", "strongest")
        for claim in best:
            table.add_row(
                claim.field,
                str(claim.value)[:50],
                str(claim.source_count),
                tier_name(claim.best_tier),
            )
        console.print("\n[bold]Best-supported claims[/bold]")
        console.print(table)


def _read_csv(path: Path) -> list[tuple[str, str | None]]:
    if not path.exists():
        console.print(f"[red]No such file: {path}[/red]")
        raise typer.Exit(code=2)
    out: list[tuple[str, str | None]] = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv_module.DictReader(handle)
        if reader.fieldnames is None or "domain" not in reader.fieldnames:
            console.print(
                f"[red]{path} needs a 'domain' column. Found: "
                f"{reader.fieldnames}[/red]"
            )
            raise typer.Exit(code=2)
        for row in reader:
            dom = (row.get("domain") or "").strip()
            if dom:
                out.append((dom, (row.get("name") or "").strip() or None))
    return out


def _print_summary(results) -> None:
    table = Table(
        "domain",
        "status",
        "facts",
        "inf",
        "unk",
        "coverage",
        "time",
        "turns",
        "research",
        "synth",
        "cost",
    )
    for r in results:
        stats = r.stats or {}
        usage = r.usage or {}
        coverage = stats.get("evidence_coverage")

        table.add_row(
            r.domain,
            r.status,
            str(stats.get("facts", 0)),
            str(stats.get("inferences", 0)),
            str(stats.get("unknowns", 0)),
            f"{coverage:.0%}" if coverage is not None else "-",
            f"{r.duration_s:.0f}s" if r.duration_s else "-",
            str(usage.get("turns", "-")),
            format_usd(usage.get("research_cost_usd")),
            format_usd(usage.get("synthesis_cost_usd")),
            format_usd(r.cost_usd),
        )
    console.print()
    console.print(table)


if __name__ == "__main__":
    app()
