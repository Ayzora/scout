"""Runtime configuration, loaded from the environment / .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Minimum the API accepts for an advisory task budget.
MIN_TASK_BUDGET_TOKENS = 20_000

VALID_EFFORTS = ("low", "medium", "high", "xhigh", "max")

# How the agent reaches pages. All three record through the same Recorder into the
# same schema, so a run of each on one company is directly comparable.
#
#   browser          Scout's own seven Playwright tools.
#   fetch            No browser; server-side web_search / web_fetch only.
#   browser_toolset  The same Playwright browser behind Anthropic's
#                    browser_toolset_20260801 interface, to measure whether its
#                    standard vocabulary navigates better than Scout's own.
#
# See build_tools in agent/tools.py and browser/toolset.py.
VALID_ENGINES = ("browser", "fetch", "browser_toolset")
DEFAULT_ENGINE = "browser"


@dataclass(frozen=True)
class DepthProfile:
    """How wide and how deep a run is allowed to go."""

    max_branches: int
    max_children: int
    description: str


# Depth is a count of branches, not a bigger budget for one conversation. A single
# conversation re-reads its whole history every turn, so its cost grows with the square
# of its length; the same work split across short branches grows linearly.
DEPTH_PROFILES = {
    "shallow": DepthProfile(1, 0, "one pass, as before the tree existed"),
    "standard": DepthProfile(4, 0, "the main areas, researched separately"),
    "deep": DepthProfile(6, 4, "every area, plus follow-ups on what it finds"),
}
VALID_DEPTHS = tuple(DEPTH_PROFILES)
DEFAULT_DEPTH = "standard"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    """Everything Scout needs to run, resolved once at startup."""

    model: str
    effort: str
    engine: str
    depth: str
    synthesis_model: str
    task_budget_tokens: int
    headed: bool
    context_editing: bool
    max_steps: int
    page_timeout_ms: int
    respect_robots: bool
    #: Which country's company register to ask. None means "work it out from the
    #: domain", which is right far more often than any single default, because a
    #: fixed default is how a tool ends up asking Companies House about a German
    #: company and reporting that it does not exist.
    country: str | None
    data_dir: Path

    @property
    def db_path(self) -> Path:
        return self.data_dir / "scout.db"

    @property
    def db_url(self) -> str:
        return f"sqlite+pysqlite:///{self.db_path}"

    @property
    def screenshot_dir(self) -> Path:
        return self.data_dir / "screenshots"

    @property
    def depth_profile(self) -> DepthProfile:
        return DEPTH_PROFILES[self.depth]

    @property
    def run_budget_tokens(self) -> int:
        """Ceiling for a whole company, across every branch.

        ``task_budget_tokens`` is per branch, so without a ceiling a deep run's cost
        would be the branch budget times however many branches the planner asked for.
        """
        profile = self.depth_profile
        return self.task_budget_tokens * (profile.max_branches + profile.max_children)

    @staticmethod
    def api_key() -> str | None:
        """Read lazily, so commands that need no API key still run without one.

        The ``.env.example`` placeholder counts as absent, so a fresh install reports
        a missing key rather than an authentication error.
        """
        raw = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
        if not raw or "..." in raw:
            return None
        return raw


def load_settings() -> Settings:
    model = os.getenv("SCOUT_MODEL", "claude-haiku-5-5").strip()
    effort = os.getenv("SCOUT_EFFORT", "medium").strip().lower()
    if effort not in VALID_EFFORTS:
        raise ValueError(
            f"SCOUT_EFFORT must be one of {', '.join(VALID_EFFORTS)}, got {effort!r}"
        )

    engine = os.getenv("SCOUT_ENGINE", DEFAULT_ENGINE).strip().lower()
    if engine not in VALID_ENGINES:
        raise ValueError(
            f"SCOUT_ENGINE must be one of {', '.join(VALID_ENGINES)}, got {engine!r}"
        )

    depth = os.getenv("SCOUT_DEPTH", DEFAULT_DEPTH).strip().lower()
    if depth not in VALID_DEPTHS:
        raise ValueError(
            f"SCOUT_DEPTH must be one of {', '.join(VALID_DEPTHS)}, got {depth!r}"
        )

    # The main scope throttle: a larger budget means the agent keeps researching
    # past the objective.
    budget = _env_int("SCOUT_TASK_BUDGET_TOKENS", 40_000)
    if budget < MIN_TASK_BUDGET_TOKENS:
        raise ValueError(
            f"SCOUT_TASK_BUDGET_TOKENS must be at least {MIN_TASK_BUDGET_TOKENS}, got {budget}"
        )

    data_dir = Path(os.getenv("SCOUT_DATA_DIR", "./data")).expanduser().resolve()

    return Settings(
        model=model,
        effort=effort,
        engine=engine,
        depth=depth,
        synthesis_model=os.getenv("SCOUT_SYNTHESIS_MODEL", model).strip(),
        task_budget_tokens=budget,
        # Off by default. A window appearing on someone's screen mid-run, driving
        # itself, with nothing on it that says what it is, is the single most
        # alarming thing Scout used to do -- and taking the focus from whatever they
        # were typing into made it worse. The run page shows what the browser is
        # reading instead, as it happens, inside the page they are already watching.
        # SCOUT_HEADED=1 brings the real window back for debugging.
        headed=_env_bool("SCOUT_HEADED", False),
        # Off deliberately -- see context_management_arg in agent/loop.py.
        context_editing=_env_bool("SCOUT_CONTEXT_EDITING", False),
        max_steps=_env_int("SCOUT_MAX_STEPS", 60),
        # On by default. Off is an operator decision, recorded per run rather
        # than hidden, and it does not enable anything else: no CAPTCHA solving,
        # no logins, no evasion.
        respect_robots=_env_bool("SCOUT_RESPECT_ROBOTS", True),
        page_timeout_ms=_env_int("SCOUT_PAGE_TIMEOUT_MS", 20_000),
        country=(os.getenv("SCOUT_COUNTRY") or "").strip() or None,
        data_dir=data_dir,
    )


# The file the dashboard writes when someone changes the key or the model there.
# Next to the project rather than in the data directory, because it is the file
# load_dotenv() already reads and the command line already honours -- two places to
# set the key, disagreeing silently, is worse than one place with a rough editor.
ENV_PATH = Path(__file__).resolve().parents[2] / ".env"


def write_env(updates: dict[str, str | None], path: Path | None = None) -> Path:
    """Set or remove keys in ``.env``, leaving everything else as it was.

    Rewritten line by line rather than regenerated: a .env is usually hand-edited and
    full of comments and settings this function knows nothing about, and replacing it
    wholesale would quietly delete them. A value of None removes the key.

    The new values are also applied to ``os.environ``, so a reload takes effect in
    this process without a restart.
    """
    path = path or ENV_PATH
    existing = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []

    out: list[str] = []
    handled: set[str] = set()
    for line in existing:
        name = line.split("=", 1)[0].strip()
        if name in updates and not line.lstrip().startswith("#"):
            handled.add(name)
            value = updates[name]
            if value is not None:
                out.append(f"{name}={value}")
            # A None value drops the line entirely.
            continue
        out.append(line)

    for name, value in updates.items():
        if name not in handled and value is not None:
            out.append(f"{name}={value}")

    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(out).rstrip("\n") + "\n"
    path.write_text(text, encoding="utf-8")
    # Readable only by its owner: it holds an API key that bills a real account.
    try:
        path.chmod(0o600)
    except OSError:
        # A filesystem that will not take a mode is not a reason to fail the write.
        pass

    for name, value in updates.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    return path


def mask_key(key: str | None) -> str | None:
    """Enough of a key to recognise it by, never enough to use.

    The dashboard has to be able to say "the key ending 4f2a is in use" so somebody
    can tell which of their keys it is. It must never be able to say more than that,
    whatever the caller asks for.
    """
    if not key:
        return None
    tail = key[-4:]
    return f"sk-ant-…{tail}"
