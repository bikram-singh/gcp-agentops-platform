import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from agents.common import config
from agents.deployer import reaper

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(reaper.audit.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTOPS_AUTO_DELETE_HOURS", "1")
    monkeypatch.setenv("AGENTOPS_EXTEND_HOURS", "1")
    return tmp_path


def live(base, name, minutes_ago, marker="APPLIED.json", key="applied_at"):
    d = base / name
    d.mkdir()
    (d / marker).write_text(json.dumps({key: (NOW - timedelta(minutes=minutes_ago)).isoformat()}))
    return d


def test_off_by_default_when_not_hosted(monkeypatch):
    monkeypatch.delenv("AGENTOPS_AUTO_DELETE_HOURS", raising=False)
    monkeypatch.delenv("AGENTOPS_IAP_AUDIENCE", raising=False)
    assert reaper.auto_delete_hours() == 0
    monkeypatch.setenv("AGENTOPS_IAP_AUDIENCE", "/projects/1/x")
    assert reaper.auto_delete_hours() == 0.5
    assert reaper.extend_hours() == 0.5


def test_only_due_runs_are_destroyed(base):
    live(base, "old", 90)
    live(base, "young", 20)
    seen = []
    res = reaper.sweep(NOW, destroy=lambda r: seen.append(r) or {"status": "destroyed"})
    assert seen == ["old"] and res[0]["status"] == "destroyed"
    events = [json.loads(x)["event"] for x in (base / "audit.jsonl").read_text().splitlines()]
    assert events == ["auto_delete_started", "auto_deleted"]


def test_partial_runs_are_reaped_too(base):
    live(base, "part", 120, marker="APPLY_FAILED.json", key="at")
    seen = []
    reaper.sweep(NOW, destroy=lambda r: seen.append(r) or {"status": "destroyed"})
    assert seen == ["part"]


def test_keep_extends_until_the_limit(base):
    d = live(base, "r", 50)
    assert reaper.deadline(d) == NOW + timedelta(minutes=10)
    assert reaper.extend("r")["extensions"] == 1
    assert reaper.deadline(d) == NOW + timedelta(minutes=70)
    reaper.extend("r")
    r = reaper.extend("r")
    assert r["status"] == "refused" and "limit is 2" in r["reason"]
    assert reaper.sweep(NOW, destroy=lambda r: pytest.fail("must not destroy")) == []


def test_failed_destroy_is_retried_three_times_then_left_alone(base):
    live(base, "stuck", 200)
    for _ in range(5):
        reaper.sweep(NOW, destroy=lambda r: {"status": "error", "reason": "boom"})
    events = [json.loads(x)["event"] for x in (base / "audit.jsonl").read_text().splitlines()]
    assert events.count("auto_delete_failed") == 3


def test_skips_when_a_person_job_is_running(base):
    live(base, "old", 90)
    lock = threading.Lock()
    lock.acquire()
    assert reaper.sweep(NOW, destroy=lambda r: pytest.fail("must wait"), lock=lock) == []
    lock.release()
    assert len(reaper.sweep(NOW, destroy=lambda r: {"status": "destroyed"}, lock=lock)) == 1
    assert lock.acquire(blocking=False)  # released again


def test_endpoints_show_deadline_and_keep(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from ui.app import app

    monkeypatch.setenv("AGENTOPS_UI_ACTIONS", "true")
    monkeypatch.setenv("AGENTOPS_AUTO_DELETE_HOURS", "1")
    monkeypatch.setenv("AGENTOPS_EXTEND_HOURS", "1")
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    d = tmp_path / "live"
    d.mkdir()
    (d / "APPLIED.json").write_text(json.dumps({"applied_at": datetime.now(timezone.utc).isoformat()}))
    c, H = TestClient(app, base_url="http://localhost:8080"), {"X-AgentOps-Action": "1"}
    run = c.get("/api/runs", headers=H).json()["runs"][0]
    assert run["deadline"] and run["extensions"] == 0
    assert c.get("/api/mode").json()["auto_delete_hours"] == 1
    assert c.post("/api/actions/live/extend", headers=H).json()["extensions"] == 1
