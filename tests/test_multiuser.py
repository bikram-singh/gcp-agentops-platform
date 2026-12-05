"""Behaviour when more than one person uses the platform at once."""
import json
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agents.common import config
from agents.security_reviewer import rules
from agents.terraform_generator import tools as gen


def _ctx(session_id):
    return SimpleNamespace(session=SimpleNamespace(id=session_id))


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(gen, "OUTPUT_DIR", str(tmp_path))
    return tmp_path


def test_a_second_design_never_overwrites_someone_elses_run_id(out):
    ok = gen.write_terraform_files("vm-demo", {"main.tf": "# a"}, _ctx("alice"))
    assert ok["status"] == "ok"
    clash = gen.write_terraform_files("vm-demo", {"main.tf": "# b"}, _ctx("bob"))
    assert clash["status"] == "error" and "vm-demo-2" in clash["error"]
    assert (out / "vm-demo" / "main.tf").read_text() == "# a"
    # the same design (generator and reviewer loop) may rewrite its own files
    assert gen.write_terraform_files("vm-demo", {"main.tf": "# a2"}, _ctx("alice"))["status"] == "ok"
    assert (out / "vm-demo" / "main.tf").read_text() == "# a2"
    # and the suggested id is free for the second design
    assert gen.write_terraform_files("vm-demo-2", {"main.tf": "# b"}, _ctx("bob"))["status"] == "ok"


def test_an_old_run_folder_without_an_owner_is_protected_too(out):
    (out / "old").mkdir()
    (out / "old" / "main.tf").write_text("# earlier")
    assert gen.write_terraform_files("old", {"main.tf": "# new"}, _ctx("carol"))["status"] == "error"
    assert (out / "old" / "main.tf").read_text() == "# earlier"


def test_called_without_a_session_it_behaves_as_before(out):
    assert gen.write_terraform_files("plain", {"main.tf": "# a"})["status"] == "ok"
    assert gen.write_terraform_files("plain", {"main.tf": "# b"})["status"] == "ok"


def test_design_finds_its_own_folder_even_when_another_design_wrote_at_the_same_time(tmp_path, monkeypatch):
    from ui import actions

    monkeypatch.setattr(actions.config, "OUTPUT_DIR", str(tmp_path))

    async def fake_stream(agent, text, job):
        job["session"] = "mine"
        for name, owner in (("mine-run", "mine"), ("theirs-run", "theirs")):  # both written after the job started
            d = tmp_path / name
            d.mkdir()
            (d / "main.tf").write_text("# x")
            (d / "DESIGN_OWNER.txt").write_text(owner)
        time.sleep(0.01)
        (tmp_path / "theirs-run" / "main.tf").write_text("# newer")

    monkeypatch.setattr(actions, "_stream", fake_stream)
    monkeypatch.setattr("agents.orchestrator.design.build_design_agent", lambda: object())
    job = {"steps": []}
    actions._design_work("A private VM in asia-south1")(job)
    assert job["run_id"] == "mine-run"
    assert not (tmp_path / "theirs-run" / "REQUEST.txt").exists()


@pytest.fixture
def jobs(monkeypatch):
    from ui import actions

    monkeypatch.setattr(actions, "_JOBS", {})
    monkeypatch.setattr(actions, "_LOCK", threading.Lock())
    monkeypatch.setattr(actions, "_persist_job", lambda j: None)
    return actions


def _wait(pred, secs=3):
    end = time.time() + secs
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_a_job_that_arrives_while_another_runs_waits_its_turn(jobs):
    gate, ran = threading.Event(), []
    first = jobs._start_job("deploy", "Deploy one", lambda j: gate.wait(5), "a", "one")
    second = jobs._start_job("plan", "Plan two", lambda j: ran.append("two"), "b", "two")
    assert "waiting" in jobs._JOBS[second] and "Deploy one" in jobs._JOBS[second]["waiting"]
    assert "waiting" not in jobs._JOBS[first] and ran == []
    gate.set()
    assert _wait(lambda: jobs._JOBS[second]["state"] == "done")
    assert ran == ["two"] and "waiting" not in jobs._JOBS[second]


def test_the_queue_has_a_limit_and_one_run_cannot_be_queued_twice(jobs):
    gate = threading.Event()
    jobs._start_job("deploy", "Deploy one", lambda j: gate.wait(5), "a", "one")
    try:
        with pytest.raises(HTTPException) as e:
            jobs._start_job("plan", "Plan again", lambda j: None, "a", "one")
        assert e.value.status_code == 409 and "already running or waiting" in e.value.detail
        for i in range(jobs.QUEUE_MAX):
            jobs._start_job("plan", f"Plan {i}", lambda j: None, "b", f"r{i}")
        with pytest.raises(HTTPException) as e:
            jobs._start_job("plan", "One too many", lambda j: None, "c", "late")
        assert "already waiting" in e.value.detail
    finally:
        gate.set()
        _wait(lambda: all(j["state"] != "running" for j in jobs._JOBS.values()))


def test_a_reloaded_page_only_picks_up_its_own_job_when_hosted(jobs, monkeypatch):
    gate = threading.Event()
    jobs._start_job("plan", "Plan one", lambda j: gate.wait(5), "alice@x.in", "one")
    try:
        monkeypatch.setattr(jobs.hosting, "iap_audience", lambda: "aud")
        monkeypatch.setattr(jobs, "_guard", lambda request: "bob@x.in")
        assert jobs.active_job(None) == {"job": None}
        monkeypatch.setattr(jobs, "_guard", lambda request: "alice@x.in")
        assert jobs.active_job(None)["job"]["run_id"] == "one"
    finally:
        gate.set()


def test_reviewer_flags_a_type_the_platform_cannot_deploy(tmp_path):
    (tmp_path / "main.tf").write_text('resource "google_datastream_stream" "j" {\n  name = "x"\n}\n'
                                      'resource "google_storage_bucket" "b" {\n  name = "x"\n}\n')
    found = [f for f in rules.quick_findings(tmp_path)]
    flagged = [f for f in found if f["rule"] == "TYPE-ALLOWLIST"]
    assert [f["resource"] for f in flagged] == ["google_datastream_stream.j"]


def test_observer_records_health_and_drift_for_the_page(tmp_path, monkeypatch):
    from agents.observer import tools as ob

    monkeypatch.setattr(ob.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(ob, "sandbox_project", lambda: "sandbox")
    run = tmp_path / "r1"
    run.mkdir()
    (run / "APPLIED.json").write_text("{}")
    state = {"values": {"root_module": {"resources": [{"type": "google_compute_network", "mode": "managed",
                                                       "address": "a", "values": {"project": "sandbox"}}]}}}

    def fake(args, cwd):
        out = json.dumps(state) if args[0] == "show" else ""
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(ob, "run_tf", fake)
    assert ob.check_deployment("r1")["healthy"] is True
    seen = json.loads((run / "OBSERVED.json").read_text())
    assert seen["healthy"] is True and seen["drift_detected"] is False
    from ui import actions

    monkeypatch.setattr(actions.config, "OUTPUT_DIR", str(tmp_path))
    assert actions.list_runs()[0]["observed"]["healthy"] is True
