import json

import pytest
from fastapi.testclient import TestClient

from agents.common import config
from agents.deployer.approval import plan_fingerprint
from ui.app import app

H = {"X-AgentOps-Action": "1"}


@pytest.fixture
def local(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTOPS_UI_ACTIONS", "true")
    monkeypatch.setenv("AGENTOPS_DEPLOY_ENABLED", "true")
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    return TestClient(app, base_url="http://localhost:8080"), tmp_path


def _planned_run(base, name="demo", passed=True):
    d = base / name
    d.mkdir()
    (d / "main.tf").write_text("# x\n")
    summary = {"run_id": name, "project": "gcp-agentops-sandbox", "planned_at": "t", "guard_passed": passed,
               "violations": [] if passed else ["too costly"], "resources": {"total": 2, "by_type": {}},
               "cost": {"low": 1, "high": 2, "cap": 100}, "fingerprint": plan_fingerprint(d)}
    (d / "plan_summary.json").write_text(json.dumps(summary))
    return d


def test_actions_off_by_default(monkeypatch):
    monkeypatch.delenv("AGENTOPS_UI_ACTIONS", raising=False)
    c = TestClient(app, base_url="http://localhost:8080")
    assert c.get("/api/mode").json()["actions"] is False
    assert c.get("/api/runs", headers=H).status_code == 403
    assert c.post("/api/actions/design", json={"request": "a" * 20}, headers=H).status_code == 403


def test_actions_need_localhost_and_header(local):
    c, _ = local
    assert c.get("/api/runs").status_code == 403  # no header
    remote = TestClient(app, base_url="http://evil.example.com")
    assert remote.get("/api/runs", headers=H).status_code == 403  # not localhost
    assert c.get("/api/runs", headers=H).status_code == 200


def test_status_flow_and_approve_needs_typed_run_id(local):
    c, base = local
    _planned_run(base)
    assert c.get("/api/runs", headers=H).json()["runs"][0]["status"] == "planned"
    assert c.post("/api/actions/demo/approve", json={"confirm": "nope"}, headers=H).status_code == 400
    assert c.post("/api/actions/demo/approve", json={"confirm": "demo"}, headers=H).json() == {"status": "approved"}
    assert c.get("/api/runs", headers=H).json()["runs"][0]["status"] == "approved"
    (base / "demo" / "main.tf").write_text("# changed\n")  # tampering invalidates approval
    assert c.get("/api/runs", headers=H).json()["runs"][0]["status"] == "stale"


def test_blocked_plan_cannot_be_approved_or_deployed(local):
    c, base = local
    _planned_run(base, "big", passed=False)
    assert c.get("/api/runs", headers=H).json()["runs"][0]["status"] == "blocked"
    assert c.post("/api/actions/big/approve", json={"confirm": "big"}, headers=H).status_code == 409
    assert c.post("/api/actions/big/deploy", headers=H).status_code == 409


def test_teardown_guards(local):
    c, base = local
    _planned_run(base)
    assert c.post("/api/actions/demo/teardown", json={"confirm": "wrong"}, headers=H).status_code == 400
    assert c.post("/api/actions/demo/teardown", json={"confirm": "demo"}, headers=H).status_code == 409  # never applied
    assert c.post("/api/actions/nope/teardown", json={"confirm": "nope"}, headers=H).status_code == 404
    assert c.post("/api/actions/..%2Fx/approve", json={"confirm": "x"}, headers=H).status_code in (400, 404)


def test_destroy_run_refuses_unapplied(monkeypatch, tmp_path):
    from agents.deployer.teardown import destroy_run

    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTOPS_SANDBOX_PROJECT", "sandbox-test")
    (tmp_path / "r1").mkdir()
    assert destroy_run("r1")["status"] == "refused"
    monkeypatch.setenv("AGENTOPS_SANDBOX_PROJECT", "gcp-agentops-platform")
    assert destroy_run("r1")["status"] == "refused"


def test_page_script_is_valid_javascript(tmp_path):
    """The page is one big string; a stray escape once broke the whole script and no server test noticed."""
    import re
    import shutil
    import subprocess

    from ui.app import PAGE

    if shutil.which("node") is None:
        pytest.skip("node not installed")
    js = re.search(r"<script>(.*)</script>", PAGE, re.S).group(1)
    f = tmp_path / "page.js"
    f.write_text(js, encoding="utf-8")
    res = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def _wait(c, job_id):
    import time

    for _ in range(100):
        j = c.get(f"/api/jobs/{job_id}", headers=H).json()
        if j["state"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_plan_is_a_separate_step(local, monkeypatch):
    c, base = local
    d = base / "demo"
    d.mkdir()
    (d / "main.tf").write_text("# x\n")
    assert c.get("/api/runs", headers=H).json()["runs"][0]["status"] == "designed"
    from agents.deployer import tools as dep

    called = []
    monkeypatch.setattr(dep, "plan_terraform", lambda rid: called.append(rid) or {"status": "planned"})
    j = _wait(c, c.post("/api/actions/demo/plan", headers=H).json()["job_id"])
    assert j["state"] == "done" and j["run_id"] == "demo" and called == ["demo"]
    assert j["steps"][0]["agent"] == "deployer_planner"
    # a failed plan surfaces as a failed job with the reason
    monkeypatch.setattr(dep, "plan_terraform", lambda rid: {"status": "error", "step": "init", "output": "boom"})
    j = _wait(c, c.post("/api/actions/demo/plan", headers=H).json()["job_id"])
    assert j["state"] == "failed" and "init" in j["error"]


def test_plan_refuses_unknown_and_deployed_runs(local):
    c, base = local
    assert c.post("/api/actions/nope/plan", headers=H).status_code == 404
    d = base / "live"
    d.mkdir()
    (d / "APPLIED.json").write_text("{}")
    assert c.post("/api/actions/live/plan", headers=H).status_code == 409


def test_runs_list_includes_resource_breakdown(local):
    c, base = local
    _planned_run(base)
    assert "by_type" in c.get("/api/runs", headers=H).json()["runs"][0]


def test_design_pipeline_has_no_planner():
    from agents.orchestrator.design import build_design_agent

    a, b = build_design_agent(), build_design_agent()  # fresh clones every call, so two can coexist
    assert [s.name for s in a.sub_agents] == ["architect", "build_and_review", "finops"]
    assert [s.name for s in b.sub_agents] == ["architect", "build_and_review", "finops"]


def test_runs_list_shows_what_each_run_created(local):
    client, base = local
    d = _planned_run(base, "named")
    (d / "REQUEST.txt").write_text("A private bucket for logs")
    s = json.loads((d / "plan_summary.json").read_text())
    s["resources"] = {"total": 2, "by_type": {}, "changes": [
        {"address": "google_storage_bucket.logs", "type": "google_storage_bucket", "actions": ["create"], "name": "my-logs"},
        {"address": "google_service_account.writer", "type": "google_service_account", "actions": ["create"], "name": None}]}
    (d / "plan_summary.json").write_text(json.dumps(s))
    run = [r for r in client.get("/api/runs", headers=H).json()["runs"] if r["run_id"] == "named"][0]
    assert run["request"] == "A private bucket for logs"
    assert run["items"] == [{"type": "google_storage_bucket", "name": "my-logs"},
                            {"type": "google_service_account", "name": "writer"}]
