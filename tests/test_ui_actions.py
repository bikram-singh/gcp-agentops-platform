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
