"""The model and the key, changed from the dashboard.

Both used to be environment variables and nothing else. That is right for one person
at a terminal and useless for anyone being handed the tool, so the dashboard writes
them to the same ``.env`` the command line reads. These tests hold the two properties
that matter: the key is never handed back, and a bad value changes nothing.
"""

from __future__ import annotations

import os
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from scout.api.app import create_app
from scout.config import load_settings, mask_key, write_env
from scout.db.session import init_db, reset_engine

KEY = "sk-ant-api03-" + "x" * 80 + "ABCD"


@pytest.fixture
def client(monkeypatch, tmp_path):
    """A dashboard whose .env is a throwaway file, not the developer's own."""
    env = tmp_path / ".env"
    monkeypatch.setattr("scout.config.ENV_PATH", env)
    monkeypatch.setattr("scout.api.app.ENV_PATH", env)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    settings = replace(load_settings(), data_dir=tmp_path)
    reset_engine()
    init_db(settings)
    with TestClient(create_app(settings)) as c:
        c.env_path = env
        yield c
    reset_engine()


def test_the_key_is_never_sent_back_to_the_browser(client):
    """Only enough of it to tell which key is in use."""
    body = client.get("/api/settings").json()
    assert body["has_key"] is True
    assert KEY not in str(body)
    # Four characters is enough to recognise a key and not enough to spend it.
    assert body["api_key"] == "sk-ant-…ABCD"


def test_every_model_is_offered_with_its_price(client):
    body = client.get("/api/settings").json()
    assert len(body["models"]) >= 3
    cheapest = body["models"][0]
    assert cheapest["relative_cost"] == 1.0
    assert all(m["input_per_mtok"] > 0 for m in body["models"])
    # Sorted cheapest first, so the multiple is against the cheapest.
    costs = [m["relative_cost"] for m in body["models"]]
    assert costs == sorted(costs)
    assert any(m["relative_cost"] > 1 for m in body["models"]), (
        "if every model costs the same there is nothing to warn anybody about"
    )


def test_choosing_a_model_changes_what_the_next_run_will_use(client):
    before = client.get("/api/health").json()["model"]
    other = next(
        m["id"] for m in client.get("/api/settings").json()["models"]
        if m["id"] != before
    )
    assert client.post("/api/settings", json={"model": other}).status_code == 200
    # Health is what the dashboard reads, so the change has to show there without
    # a restart -- that was the whole point of putting it in the interface.
    assert client.get("/api/health").json()["model"] == other
    assert f"SCOUT_MODEL={other}" in client.env_path.read_text()


def test_a_model_nobody_has_prices_for_is_refused(client):
    before = client.get("/api/health").json()["model"]
    r = client.post("/api/settings", json={"model": "gpt-4-turbo"})
    assert r.status_code == 400
    assert "unknown model" in r.json()["detail"]
    # Refused means unchanged, not half-changed.
    assert client.get("/api/health").json()["model"] == before


def test_something_that_is_not_a_key_is_refused_before_it_is_saved(client):
    r = client.post("/api/settings", json={"api_key": "hunter2"})
    assert r.status_code == 400
    assert "sk-ant-" in r.json()["detail"]
    saved = client.env_path.read_text() if client.env_path.is_file() else ""
    assert "hunter2" not in saved, "refused, but written to the file anyway"


def test_an_empty_request_is_refused_rather_than_silently_doing_nothing(client):
    assert client.post("/api/settings", json={}).status_code == 400


def test_the_key_can_be_forgotten(client, monkeypatch):
    """A shared machine is a reason to take the key back out again."""
    assert client.post("/api/settings", json={"api_key": ""}).status_code == 200
    assert client.get("/api/settings").json()["has_key"] is False


def test_nothing_changes_while_a_run_is_in_progress(client, monkeypatch):
    """Changing the model under a running job would bill the run at two rates and
    report it at one."""
    monkeypatch.setattr("scout.api.app._is_running", lambda app: True)
    r = client.post("/api/settings", json={"model": "claude-opus-5-5"})
    assert r.status_code == 409
    assert "in progress" in r.json()["detail"]


# ------------------------------------------------------------------ the file


def test_writing_one_setting_leaves_the_rest_of_the_env_alone(tmp_path):
    """A .env is hand-edited. Regenerating it would delete someone's comments and
    whatever else they keep in there."""
    env = tmp_path / ".env"
    env.write_text(
        "# my notes\nSCOUT_DEPTH=deep\nANTHROPIC_API_KEY=old\nSCOUT_HEADED=true\n"
    )
    write_env({"ANTHROPIC_API_KEY": "new"}, path=env)
    text = env.read_text()
    assert "# my notes" in text
    assert "SCOUT_DEPTH=deep" in text
    assert "SCOUT_HEADED=true" in text
    assert "ANTHROPIC_API_KEY=new" in text
    assert "ANTHROPIC_API_KEY=old" not in text


def test_a_commented_out_setting_is_not_treated_as_the_live_one(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# SCOUT_MODEL=claude-opus-5-5\n")
    write_env({"SCOUT_MODEL": "claude-haiku-5-5"}, path=env)
    text = env.read_text()
    assert "# SCOUT_MODEL=claude-opus-5-5" in text
    assert "SCOUT_MODEL=claude-haiku-5-5" in text


@pytest.mark.skipif(
    os.name == "nt",
    reason=(
        "Windows has no POSIX mode bits: os.chmod there only toggles the read-only "
        "flag, so 0o600 cannot be asserted. Access is governed by the ACL the file "
        "inherits from its folder instead, which this cannot read."
    ),
)
def test_the_env_file_is_not_readable_by_everyone(tmp_path):
    """It holds a key that bills a real account."""
    env = tmp_path / ".env"
    write_env({"ANTHROPIC_API_KEY": KEY}, path=env)
    assert env.stat().st_mode & 0o077 == 0, "the key is world- or group-readable"


def test_masking_a_missing_key_says_nothing_rather_than_something_short():
    assert mask_key(None) is None
    assert mask_key("") is None
