"""The local web server behind the dashboard.

One process serving JSON and a static page from the same port, with no separate
frontend build. Progress is read from the database rather than pushed from the
worker, so a run started from the command line shows up here too.

Loopback only, and no authentication: this is a local tool reading a local file.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from importlib import metadata
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from scout.api import queries
from scout.config import ENV_PATH, VALID_DEPTHS, Settings, load_settings
from scout.db.session import init_db

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Stamped onto the asset URLs so a cached script cannot outlive the page it belongs to.
try:
    VERSION = metadata.version("scout")
except metadata.PackageNotFoundError:  # running from a source tree, not installed
    VERSION = "dev"

# How often the event stream re-reads the database. Fast enough that a step appears
# while you are still looking at the page, slow enough to be free.
POLL_SECONDS = 1.0


class DeleteRequest(BaseModel):
    run_ids: list[int]


class SettingsRequest(BaseModel):
    """Either field may be omitted; omitted means "leave it alone"."""

    model: str | None = None
    api_key: str | None = None


class RunRequest(BaseModel):
    domains: list[str]
    objectives: str | None = None
    icp: dict[str, Any] | None = None
    depth: str | None = None
    fields: str | None = None
    label: str | None = None
    country: str | None = None


class NoStaleStatic(StaticFiles):
    """Static files that are always revalidated before they are reused.

    StaticFiles sends an ETag and a Last-Modified and no Cache-Control at all, which
    leaves the browser to guess how long it may reuse a file. Chrome guesses from the
    age of the file, so a stylesheet edited a minute ago is cached for seconds and one
    edited last week for hours -- the behaviour anybody developing against it will
    read as "my change did nothing". no-cache does not mean do not store it: the copy
    is kept and the ETag makes the check a 304 with no body.
    """

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _fingerprint(asset: str) -> str:
    """Eight hex characters of the file's contents, or the version if it is gone."""
    path = STATIC_DIR / "assets" / asset
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:8]
    except OSError:
        return VERSION


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    init_db(settings)

    app = FastAPI(title="Scout", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.settings = settings
    # One research run at a time. The engine is sequential today, and starting a
    # second would have two workers writing the same SQLite file for no gain.
    app.state.worker: threading.Thread | None = None

    @app.get("/api/health")
    def health() -> dict:
        from scout import jurisdictions

        live: Settings = app.state.settings
        return {
            "ok": True,
            "database": str(live.db_path),
            "model": live.model,
            "engine": live.engine,
            "country": live.country,
            "countries": jurisdictions.choices(),
            "depth": live.depth,
            "api_key": bool(live.api_key()),
            "running": _is_running(app),
        }

    # ---------------------------------------------------------- connections
    #
    # Some of what a lead list needs is published only behind a sign-in. The operator
    # signs in themselves, in a window they can see, and Scout keeps the cookie for
    # thirty days. It never sees a password. See scout.browser.connections.

    @app.get("/api/connections")
    def list_connections() -> dict:
        from scout.browser import connections as conn

        live: Settings = app.state.settings
        job = getattr(app.state, "connecting", None)
        return {
            "connectors": [conn.status(live, n) for n in conn.CONNECTORS],
            "ttl_days": conn.SESSION_TTL_DAYS,
            "max_pages_per_run": conn.MAX_PAGES_PER_RUN,
            "connecting": job["name"] if job and job["thread"].is_alive() else None,
            "message": job["message"] if job else None,
        }

    @app.post("/api/connections/{name}/connect")
    def start_connect(name: str) -> dict:
        """Open a sign-in window on this machine.

        Only works where the browser can appear in front of somebody: the server runs
        on the operator's own machine, which is the only way Scout is deployed.
        """
        from scout.browser import connections as conn

        if name not in conn.CONNECTORS:
            raise HTTPException(
                status_code=404,
                detail=f"no connector named {name!r}; "
                f"known: {', '.join(conn.CONNECTORS)}",
            )
        if _is_running(app):
            raise HTTPException(
                status_code=409,
                detail="a research run is in progress; signing in needs the browser",
            )
        job = getattr(app.state, "connecting", None)
        if job and job["thread"].is_alive():
            raise HTTPException(
                status_code=409, detail=f"already signing in to {job['name']}"
            )

        live: Settings = app.state.settings
        state: dict = {"name": name, "message": "Opening the sign-in window.",
                       "error": None, "thread": None}

        def work() -> None:
            try:
                conn.connect(
                    live,
                    name,
                    on_status=lambda m: state.__setitem__("message", m),
                )
            except conn.SignInTimeout as exc:
                state["message"] = str(exc)
                state["error"] = "timeout"
            except Exception as exc:  # noqa: BLE001 - reported, not raised into a thread
                state["message"] = f"sign-in failed: {exc}"
                state["error"] = "failed"

        thread = threading.Thread(target=work, daemon=True)
        state["thread"] = thread
        app.state.connecting = state
        thread.start()
        return {"started": True, "name": name}

    @app.get("/api/connections/{name}")
    def read_connection(name: str) -> dict:
        from scout.browser import connections as conn

        if name not in conn.CONNECTORS:
            raise HTTPException(status_code=404, detail=f"no connector named {name!r}")
        live: Settings = app.state.settings
        job = getattr(app.state, "connecting", None)
        body = conn.status(live, name)
        if job and job["name"] == name:
            body["connecting"] = job["thread"].is_alive()
            body["message"] = job["message"]
            body["error"] = job["error"]
        return body

    @app.delete("/api/connections/{name}")
    def drop_connection(name: str) -> dict:
        """Forget a session. The site itself still has one; this drops our copy."""
        from scout.browser import connections as conn

        if name not in conn.CONNECTORS:
            raise HTTPException(status_code=404, detail=f"no connector named {name!r}")
        if _is_running(app):
            raise HTTPException(
                status_code=409,
                detail="a research run is in progress and may be using it",
            )
        live: Settings = app.state.settings
        return {"forgotten": conn.forget(live, name), **conn.status(live, name)}

    # ------------------------------------------------------------- settings
    #
    # The key and the model were environment variables and nothing else, which is
    # fine for the command line and useless in a dashboard somebody else is driving.
    # Both are written to the same .env the command line reads, so the two cannot
    # drift apart.

    @app.get("/api/settings")
    def read_settings() -> dict:
        """What Scout is set to, and what it could be set to.

        The key is never returned, only enough of it to recognise which key it is.
        """
        from scout.agent.pricing import PRICES_PER_MTOK
        from scout.config import mask_key

        live: Settings = app.state.settings
        cheapest = min(r["input"] for r in PRICES_PER_MTOK.values())
        models = []
        for name, rates in sorted(
            PRICES_PER_MTOK.items(), key=lambda kv: kv[1]["input"]
        ):
            factor = rates["input"] / cheapest
            models.append(
                {
                    "id": name,
                    "input_per_mtok": rates["input"],
                    "output_per_mtok": rates["output"],
                    # Relative to the cheapest model rather than a fixed figure, so
                    # the warning stays true when the price list changes.
                    "relative_cost": round(factor, 1),
                    "current": name == live.model,
                }
            )
        return {
            "model": live.model,
            "models": models,
            "api_key": mask_key(live.api_key()),
            "has_key": bool(live.api_key()),
            "engine": live.engine,
            "depth": live.depth,
        }

    @app.post("/api/settings")
    def write_settings(request: SettingsRequest) -> dict:
        """Change the key, the model, or both. Takes effect on the next run."""
        from scout.agent.pricing import PRICES_PER_MTOK
        from scout.config import mask_key, write_env

        if _is_running(app):
            raise HTTPException(
                status_code=409,
                detail="a run is in progress; wait for it to finish before changing "
                "the key or the model",
            )

        updates: dict[str, str | None] = {}
        if request.model is not None:
            if request.model not in PRICES_PER_MTOK:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"unknown model {request.model!r}; choose one of "
                        + ", ".join(sorted(PRICES_PER_MTOK))
                    ),
                )
            updates["SCOUT_MODEL"] = request.model

        if request.api_key is not None:
            key = request.api_key.strip()
            if key and not key.startswith("sk-ant-"):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "that does not look like an Anthropic API key. They begin "
                        "sk-ant-. Nothing has been saved."
                    ),
                )
            # An empty string means "forget the key", which is a thing somebody may
            # reasonably want to do on a shared machine.
            updates["ANTHROPIC_API_KEY"] = key or None

        if not updates:
            raise HTTPException(status_code=400, detail="nothing to change")

        write_env(updates)
        app.state.settings = load_settings()
        live: Settings = app.state.settings
        return {
            "model": live.model,
            "api_key": mask_key(live.api_key()),
            "has_key": bool(live.api_key()),
            "saved_to": str(ENV_PATH),
        }

    @app.get("/api/totals")
    def totals() -> dict:
        return queries.totals(settings)

    @app.get("/api/runs")
    def runs(limit: int = 50, archived: bool = False) -> list[dict]:
        """The run list. Archived runs are a separate list, not a flag in this one."""
        return queries.list_runs(settings, limit=limit, archived=archived)

    @app.get("/api/runs/{run_id}")
    def run_detail(run_id: int) -> dict:
        data = queries.get_run(settings, run_id)
        if data is None:
            raise HTTPException(status_code=404, detail=f"no run {run_id}")
        return data

    @app.get("/api/company-runs/{company_run_id}")
    def company_detail(company_run_id: int) -> dict:
        data = queries.get_company_run(settings, company_run_id)
        if data is None:
            raise HTTPException(
                status_code=404, detail=f"no company run {company_run_id}"
            )
        return data

    @app.get("/api/company-runs/{company_run_id}/steps")
    def company_steps(company_run_id: int) -> list[dict]:
        return queries.get_steps(settings, company_run_id)

    @app.get("/api/company-runs/{company_run_id}/screenshot")
    def company_screenshot(company_run_id: int):
        """The most recent page the browser rendered for this company.

        This is what makes the browser watchable without a window appearing: the run
        page shows the picture, in the tab the operator is already looking at, and
        nothing takes their focus. Served from the file the step already wrote, so
        watching costs a file read rather than a second screenshot.
        """
        from fastapi.responses import FileResponse

        shot = queries.latest_screenshot(settings, company_run_id)
        if shot is None:
            raise HTTPException(status_code=404, detail="no screenshot yet")
        path = Path(shot)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="screenshot no longer on disk")
        return FileResponse(
            path,
            media_type="image/png",
            # Never cached: the point of the picture is that it is the current one.
            headers={"Cache-Control": "no-store"},
        )

    # ------------------------------------------------------------------ exports
    #
    # The same four formats the CLI writes, downloadable from the page showing the
    # run. A client-facing tool is asked for the results in a file, and answering
    # that with "there is a command for it" is not an answer.

    EXPORTS = {
        "csv": ("text/csv", "export_run_csv"),
        "xlsx": (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "export_run_xlsx",
        ),
        "json": ("application/json", "export_run_json"),
        "md": ("text/markdown; charset=utf-8", "export_run_markdown"),
    }

    @app.get("/api/runs/{run_id}/export.{fmt}")
    def export_run(run_id: int, fmt: str):
        """Download a run in one of four formats.

        Built in a temporary directory and returned as bytes, not streamed from the
        file. Streaming meant deleting the file in a background task once the
        response was sent, and a browser that asks twice -- which Chrome does -- got
        the second answer after the delete. The file was there, the download failed,
        and nothing in the log said why. A dossier is kilobytes; holding one in
        memory costs nothing next to being wrong intermittently.
        """
        import tempfile

        from fastapi.responses import Response

        import scout.export as export_module

        fmt = fmt.lower()
        if fmt not in EXPORTS:
            raise HTTPException(
                status_code=404,
                detail=f"unknown format {fmt!r}; try {', '.join(EXPORTS)}",
            )
        run = queries.get_run(settings, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"no run {run_id}")

        media_type, writer_name = EXPORTS[fmt]
        writer = getattr(export_module, writer_name)
        label = (run.get("label") or f"run-{run_id}").strip()
        slug = "".join(
            ch if ch.isalnum() or ch in "-_" else "-" for ch in label.lower()
        ).strip("-") or f"run-{run_id}"
        name = f"{slug}.{fmt}"

        with tempfile.TemporaryDirectory(prefix="scout-export-") as tmp:
            out_path = Path(tmp) / name
            try:
                writer(settings, run_id, out_path)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            body = out_path.read_bytes()

        return Response(
            content=body,
            media_type=media_type,
            headers={
                # Without this the browser names the file after the URL, so every
                # download lands as "export.json" whatever run it came from.
                "Content-Disposition": f'attachment; filename="{name}"',
                "Content-Length": str(len(body)),
            },
        )

    # ------------------------------------------------------------ verification
    #
    # Re-reads every cited page and checks the quote is on it. No model, no API key,
    # no cost -- which is why it can be a button rather than a decision.

    @app.post("/api/runs/{run_id}/verify")
    def verify_run_endpoint(run_id: int) -> dict:
        """Start a verification of every source in a run, in the background."""
        if queries.get_run(settings, run_id) is None:
            raise HTTPException(status_code=404, detail=f"no run {run_id}")
        if _verifying(app):
            raise HTTPException(
                status_code=409, detail="a verification is already running"
            )

        def work() -> None:
            import time

            from scout.verify import save_report, verify_run

            started = time.monotonic()
            report = verify_run(settings, run_id)
            if report.checks:
                save_report(settings, report, duration_s=time.monotonic() - started)

        worker = threading.Thread(target=work, daemon=True, name="scout-verify")
        app.state.verifier = worker
        worker.start()
        return {"started": True, "run_id": run_id}

    @app.get("/api/runs/{run_id}/verify")
    def verification_status(run_id: int) -> dict:
        """Whether a check is running, and what the last one found."""
        return {
            "running": _verifying(app),
            "companies": queries.verifications(settings, run_id),
        }

    def _check(request: DeleteRequest, verb: str) -> None:
        """Both endpoints take a list of runs and neither runs while a worker does."""
        if not request.run_ids:
            raise HTTPException(status_code=400, detail="no runs given")
        if _is_running(app):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"a run is in progress; wait for it to finish before {verb} "
                    "anything"
                ),
            )

    def _or_fail(result: dict, key: str) -> dict:
        """Say why nothing happened, rather than reporting success over a no-op."""
        if not result[key] and result["refused"]:
            raise HTTPException(
                status_code=409, detail="; ".join(result["refused"].values())
            )
        if not result[key] and result["missing"]:
            raise HTTPException(
                status_code=404,
                detail="no such run: " + ", ".join(str(i) for i in result["missing"]),
            )
        return result

    @app.post("/api/runs/archive")
    def archive_runs_endpoint(request: DeleteRequest) -> dict:
        """Move runs to the archive: out of the list, still in the database.

        A POST rather than a DELETE because it takes a list, and because it is not a
        delete -- nothing is removed here, and a restore puts it straight back.
        """
        from scout.db.runs import archive_runs

        _check(request, "archiving")
        return _or_fail(archive_runs(settings, request.run_ids).as_dict(), "runs")

    @app.post("/api/runs/restore")
    def restore_runs_endpoint(request: DeleteRequest) -> dict:
        """Take runs back out of the archive."""
        from scout.db.runs import restore_runs

        _check(request, "restoring")
        return _or_fail(restore_runs(settings, request.run_ids).as_dict(), "runs")

    @app.post("/api/runs/delete")
    def delete_runs_endpoint(request: DeleteRequest) -> dict:
        """Delete archived runs and everything recorded under them. Irreversible.

        Only archived runs: the archive is the step that makes this a second decision
        rather than a mis-click, and the API enforces that rather than trusting the
        interface to offer the button in the right place.
        """
        from scout.db.runs import delete_runs

        _check(request, "deleting")
        return _or_fail(
            delete_runs(settings, request.run_ids).as_dict(), "deleted"
        )

    @app.post("/api/totals/reset")
    def reset_totals_endpoint() -> dict:
        """Delete every run, so the dashboard's counters start from nothing.

        Refused while a run is going, rather than deleting around it: the counters are
        the point of the button, and they would be wrong again by the time the page
        reloaded.
        """
        from scout.db.runs import reset_runs

        if _is_running(app):
            raise HTTPException(
                status_code=409, detail="a run is in progress; stop it first"
            )
        out = reset_runs(settings).as_dict()
        out["totals"] = queries.totals(settings)
        return out

    @app.post("/api/runs")
    def start_run(request: RunRequest) -> dict:
        """Start a research run in the background. Costs money, so it checks first."""
        if _is_running(app):
            raise HTTPException(status_code=409, detail="a run is already in progress")

        # The request is checked before the configuration, so a caller hears what is
        # wrong with what they asked for rather than what is wrong with the machine.
        domains = [d.strip() for d in request.domains if d.strip()]
        if not domains:
            raise HTTPException(status_code=400, detail="give at least one domain")
        if not request.objectives and not request.icp:
            raise HTTPException(
                status_code=400,
                detail=(
                    "this run has no goal. Give objectives or an ICP, or Scout will "
                    "research whatever it finds first."
                ),
            )
        # Whatever the dashboard was last set to, not what it started with.
        run_settings = app.state.settings
        if request.country:
            from scout import jurisdictions

            code = jurisdictions.normalise(request.country)
            if code is None:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"no register is configured for {request.country!r}. "
                        "Leave it unset to work it out from the domain."
                    ),
                )
            run_settings = replace(run_settings, country=code)
        if request.depth:
            if request.depth not in VALID_DEPTHS:
                raise HTTPException(
                    status_code=400,
                    detail=f"depth must be one of {', '.join(VALID_DEPTHS)}",
                )
            run_settings = replace(run_settings, depth=request.depth)

        if not settings.api_key():
            raise HTTPException(
                status_code=400,
                detail="no ANTHROPIC_API_KEY set; add it to .env and restart",
            )

        run_id = _launch(app, run_settings, request, domains)
        return {"run_id": run_id}

    @app.get("/api/runs/{run_id}/events")
    async def events(run_id: int) -> StreamingResponse:
        """Server-sent events: the run as it changes, read from the database."""

        async def stream():
            last = None
            idle = 0
            while idle < 1800:  # give up after half an hour of nothing happening
                data = await asyncio.to_thread(queries.get_run, settings, run_id)
                if data is None:
                    yield _sse({"error": f"no run {run_id}"})
                    return
                payload = json.dumps(data, default=str)
                if payload != last:
                    last = payload
                    idle = 0
                    yield f"data: {payload}\n\n"
                else:
                    idle += 1
                if data["status"] in ("done", "failed") and not _is_running(app):
                    yield "event: end\ndata: {}\n\n"
                    return
                await asyncio.sleep(POLL_SECONDS)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    if STATIC_DIR.exists():
        app.mount(
            "/assets", NoStaleStatic(directory=STATIC_DIR / "assets"), name="assets"
        )

        @app.get("/")
        def index() -> HTMLResponse:
            """The page, with a build stamp on each asset URL.

            With no build step the browser caches the page, the script and the
            stylesheet as three independent files, so an updated index.html can be
            served to a tab still running last week's app.js. That pairing is not a
            visible error: the page loads, and the only symptom is that a route added
            in the new HTML does nothing and its nav item never highlights. Stamping
            the version makes the mismatch impossible instead of hard to recognise.

            Read per request rather than cached, because the file is edited while the
            server runs and a dashboard that needs a restart to show a change is worse
            than a file read that costs microseconds.

            The stamp is the asset's own fingerprint, not the release version. It was
            the version, which changes a few times a year while these two files change
            many times a day: the URL stayed /assets/app.css?v=0.2.0, so the browser
            kept answering it out of its own cache and a restarted server changed
            nothing on screen. Anyone editing the dashboard concluded the edit had not
            worked.
            """
            html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
            for asset in ("app.css", "app.js"):
                html = html.replace(
                    f"/assets/{asset}", f"/assets/{asset}?v={_fingerprint(asset)}"
                )
            return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    return app


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, default=str)}\n\n"


def _is_running(app: FastAPI) -> bool:
    worker = getattr(app.state, "worker", None)
    return bool(worker and worker.is_alive())


def _verifying(app: FastAPI) -> bool:
    worker = getattr(app.state, "verifier", None)
    return bool(worker and worker.is_alive())


def _launch(
    app: FastAPI, settings: Settings, request: RunRequest, domains: list[str]
) -> int:
    """Create the run row, then do the research on a background thread.

    The row is created here rather than in the thread so the caller gets an id to
    watch immediately, instead of polling for a run that may not exist yet.
    """
    from scout.agent.loop import create_run, finish_run, research_company
    from scout.agent.prompts import parse_collect
    from anthropic import Anthropic

    # Anything in "what to collect" that was not a field name is a sentence about
    # what the person wants, so it joins the objectives rather than being dropped.
    fields, extra = parse_collect(request.fields)
    objectives = " ".join(
        part for part in [request.objectives, extra] if part and part.strip()
    ).strip() or None
    run_id = create_run(
        settings,
        label=request.label,
        objectives=objectives,
        requested_fields=fields,
        icp=request.icp,
    )

    def work() -> None:
        client = Anthropic(api_key=settings.api_key())
        for domain in domains:
            try:
                research_company(
                    client=client,
                    settings=settings,
                    run_id=run_id,
                    domain=domain,
                    name=None,
                    objectives=objectives,
                    requested_fields=fields,
                    icp=request.icp,
                )
            except Exception:
                # research_company records its own failure row; a crash here must
                # not take the rest of the batch with it.
                continue
        finish_run(settings, run_id)

    thread = threading.Thread(target=work, name=f"scout-run-{run_id}", daemon=True)
    app.state.worker = thread
    thread.start()
    return run_id
