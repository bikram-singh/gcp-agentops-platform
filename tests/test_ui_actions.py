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


def test_audit_endpoint_and_live_since(local):
    client, base = local
    rows = [{"ts": "2026-01-01T00:00:00+00:00", "event": "planned", "run_id": "x", "actor": "a@b.c",
             "details": json.dumps({"total": 3})},
            {"ts": "2026-01-01T01:00:00+00:00", "event": "applied", "run_id": "x", "actor": "a@b.c", "details": "{}"}]
    (base / "audit.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    got = client.get("/api/audit", headers=H).json()["rows"]
    assert [r["event"] for r in got] == ["applied", "planned"] and got[1]["details"] == {"total": 3}
    d = _planned_run(base, "live")
    (d / "APPLIED.json").write_text(json.dumps({"applied_at": "2026-01-01T00:00:00+00:00"}))
    run = [r for r in client.get("/api/runs", headers=H).json()["runs"] if r["run_id"] == "live"][0]
    assert run["live_since"] == "2026-01-01T00:00:00+00:00"
    m = client.get("/api/mode").json()
    assert m["max_live"] == 3 and m["warn_hours"] == 1


def test_deploy_endpoint_refuses_when_limit_reached(local, monkeypatch):
    client, base = local
    monkeypatch.setenv("AGENTOPS_MAX_LIVE_RUNS", "1")
    other = base / "busy"
    other.mkdir()
    (other / "APPLIED.json").write_text("{}")
    d = _planned_run(base, "next")
    from agents.deployer.approval import write_approval
    assert write_approval(d)[0]
    r = client.post("/api/actions/next/deploy", headers=H)
    assert r.status_code == 409 and "limit 1" in r.json()["detail"]


def test_design_is_written_to_the_audit_trail(local, monkeypatch):
    from ui import actions

    client, base = local

    async def fake_stream(agent, text, job):
        (base / "new-run").mkdir()
        (base / "new-run" / "main.tf").write_text("# terraform")

    monkeypatch.setattr(actions, "_stream", fake_stream)
    job = {"steps": []}
    actions._design_work("A private bucket for logs")(job)
    assert job["run_id"] == "new-run"
    assert (base / "new-run" / "REQUEST.txt").read_text() == "A private bucket for logs"
    rows = client.get("/api/audit", headers=H).json()["rows"]
    assert rows[0]["event"] == "designed" and rows[0]["details"]["request"] == "A private bucket for logs"


def test_remove_run_only_when_nothing_is_deployed(local):
    c, base = local
    d = _planned_run(base, "old")
    _planned_run(base, "live")
    (base / "live" / "APPLIED.json").write_text("{}")
    assert c.post("/api/actions/live/remove", headers=H).status_code == 409
    assert (base / "live").exists()
    assert c.post("/api/actions/old/remove", headers=H).json() == {"removed": "old"}
    assert not d.exists()


def test_remove_finished_keeps_live_runs(local):
    c, base = local
    _planned_run(base, "gone")
    (base / "gone" / "DESTROYED.json").write_text("{}")
    _planned_run(base, "live")
    (base / "live" / "APPLIED.json").write_text("{}")
    r = c.post("/api/actions/remove-finished", headers=H).json()
    assert r["removed"] == ["gone"] and (base / "live").exists() and not (base / "gone").exists()


def test_tested_requests_come_from_applied_runs_and_survive_removal(local):
    from ui import actions

    c, base = local
    d = _planned_run(base, "good")
    (d / "REQUEST.txt").write_text("A  Cloud Tasks queue\nin asia-south1")
    (d / "APPLIED.json").write_text("{}")
    actions._remember_tested(d)
    (d / "DESTROYED.json").write_text("{}")
    (d / "APPLIED.json").unlink()
    assert c.post("/api/actions/good/remove", headers=H).status_code == 200
    assert c.get("/api/tested", headers=H).json()["requests"] == ["A Cloud Tasks queue in asia-south1"]


def test_quality_tile_reads_the_newest_evaluation(local, monkeypatch):
    c, base = local
    ev = base / "evals"
    monkeypatch.setenv("AGENTOPS_EVALS_DIR", str(ev))
    assert c.get("/api/quality").json() == {}
    ev.mkdir()
    (ev / "20261203T100000Z-1.json").write_text(json.dumps({"at": "a", "passed": 8, "total": 12, "usd": 1.3}))
    (ev / "20261203T200000Z-2.json").write_text(json.dumps({"at": "b", "passed": 12, "total": 12, "usd": 1.7, "run_url": "u"}))
    (ev / "20261204T000000Z-3.json").write_text("not json")
    q = c.get("/api/quality").json()
    assert q["passed"] == 12 and q["total"] == 12 and q["run_url"] == "u"


def test_job_outcome_is_kept_so_a_reloaded_page_can_show_it(local):
    import time

    from ui import actions as acts

    c, base = local
    _planned_run(base, "demo")

    def work(j):
        j["steps"].append({"agent": "deployer_applier", "text": "it failed"})
        raise RuntimeError("Error 403: API not enabled")

    jid = acts._start_job("deploy", "Deploy demo", work, "u", "demo")
    for _ in range(50):
        if acts._JOBS[jid]["state"] != "running":
            break
        time.sleep(0.05)
    got = c.get("/api/runs/demo/last_job", headers=H).json()["job"]
    assert got["state"] == "failed" and "403" in got["error"] and got["steps"][0]["agent"] == "deployer_applier"
    row = [r for r in c.get("/api/runs", headers=H).json()["runs"] if r["run_id"] == "demo"][0]
    assert row["last_job"]["state"] == "failed"
    assert c.get("/api/jobs/active", headers=H).json() == {"job": None}


def test_a_running_job_can_be_found_again(local):
    import threading

    from ui import actions as acts

    c, base = local
    _planned_run(base, "demo2")
    gate = threading.Event()
    jid = acts._start_job("plan", "Plan demo2", lambda j: gate.wait(5), "u", "demo2")
    try:
        job = c.get("/api/jobs/active", headers=H).json()["job"]
        assert job["id"] == jid and job["kind"] == "plan" and job["run_id"] == "demo2"
    finally:
        gate.set()


def test_timeline_lists_only_this_runs_events_and_runs_show_who_approved(local):
    c, base = local
    d = _planned_run(base, "one")
    _planned_run(base, "two")
    (d / "APPROVAL.json").write_text(json.dumps({"approved_by": "admin@x.in", "approved_at": "2026-12-04T10:00:00+00:00",
                                                 "fingerprint": plan_fingerprint(d)}))
    rows = [{"ts": "2026-12-04T09:00:00+00:00", "event": "designed", "run_id": "one", "actor": "a@x.in", "details": "{}"},
            {"ts": "2026-12-04T09:30:00+00:00", "event": "designed", "run_id": "two", "actor": "b@x.in", "details": "{}"},
            {"ts": "2026-12-04T10:05:00+00:00", "event": "applied", "run_id": "one", "actor": "a@x.in",
             "details": json.dumps({"resources": 13, "secret": "x"})}]
    (base / "audit.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    t = c.get("/api/runs/one/timeline", headers=H).json()["events"]
    assert [e["event"] for e in t] == ["designed", "applied"]
    assert t[1]["details"] == {"resources": 13}  # only known keys are passed to the page
    assert c.get("/api/runs/bad id/timeline", headers=H).status_code in (400, 404)
    mine = {r["run_id"]: r for r in c.get("/api/runs", headers=H).json()["runs"]}
    assert mine["one"]["approved_by"] == "admin@x.in" and mine["two"]["approved_by"] is None


def test_design_that_writes_nothing_fails_loudly_and_never_reuses_an_old_run(tmp_path, monkeypatch):
    from ui import actions

    old = tmp_path / "vm-priv-f357"
    old.mkdir()
    (old / "REQUEST.txt").write_text("original request")
    monkeypatch.setattr(actions.config, "OUTPUT_DIR", str(tmp_path))

    async def fake_stream(agent, text, job):
        job["steps"].append({"agent": "architect", "text": "Which region do you want?"})

    monkeypatch.setattr(actions, "_stream", fake_stream)
    monkeypatch.setattr("agents.orchestrator.design.build_design_agent", lambda: object())
    job = {"steps": []}
    import pytest

    with pytest.raises(RuntimeError, match="needs more detail.*Which region"):
        actions._design_work("A Cloud Spanner instance")(job)
    assert (old / "REQUEST.txt").read_text() == "original request"
    assert "run_id" not in job


def test_design_that_rewrites_an_existing_run_folder_is_found(tmp_path, monkeypatch):
    import os
    import time

    from ui import actions

    old = tmp_path / "spanner-asia"
    old.mkdir()
    (old / "main.tf").write_text("# first design")
    past = time.time() - 3600
    os.utime(old / "main.tf", (past, past))
    other = tmp_path / "vm-priv-f357"
    other.mkdir()
    (other / "main.tf").write_text("# untouched")
    os.utime(other / "main.tf", (past, past))
    monkeypatch.setattr(actions.config, "OUTPUT_DIR", str(tmp_path))

    async def fake_stream(agent, text, job):
        (old / "main.tf").write_text("# second design, same run id")

    monkeypatch.setattr(actions, "_stream", fake_stream)
    monkeypatch.setattr("agents.orchestrator.design.build_design_agent", lambda: object())
    job = {"steps": []}
    actions._design_work("A Cloud Spanner instance")(job)
    assert job["run_id"] == "spanner-asia"
    assert (old / "REQUEST.txt").read_text().startswith("A Cloud Spanner")
    assert not (other / "REQUEST.txt").exists()
