import json
import subprocess

import pytest

from agents.deployer import approval, guard, tools as dep
from agents.observer import tools as obs
from tests.test_security_rules import GOOD


def rc(addr, rtype, actions=("create",), after=None):
    return {"address": addr, "type": rtype, "change": {"actions": list(actions), "after": after or {}}}


def test_guard_allows_simple_create():
    plan = {"resource_changes": [rc("a", "google_compute_network"), rc("b", "random_password")]}
    assert guard.evaluate_plan(plan, 10, 100) == []


def test_guard_blocks_type_update_delete_and_cost():
    plan = {"resource_changes": [rc("a", "google_compute_interconnect_attachment"), rc("b", "google_compute_network", ("delete",))]}
    v = guard.evaluate_plan(plan, 500, 100)
    assert len(v) == 3 and any("cost" in x for x in v)


def test_guard_iam_rules():
    bad = {"resource_changes": [
        rc("i1", "google_project_iam_member", after={"role": "roles/editor", "member": "serviceAccount:x@y"}),
        rc("i2", "google_project_iam_member", after={"role": "roles/run.invoker", "member": "user:a@b.com"})]}
    assert len(guard.evaluate_plan(bad, 0, 100)) == 2
    unknown = {"resource_changes": [rc("i3", "google_project_iam_member", after={"role": "roles/run.invoker"})],
               "configuration": {"root_module": {"resources": [
                   {"address": "i3", "expressions": {"member": {"references": ["google_service_account.app.email"]}}}]}}}
    assert guard.evaluate_plan(unknown, 0, 100) == []


def test_guard_looks_up_a_for_each_iam_member_by_its_resource_not_its_key():
    addr = 'google_project_iam_member.node_roles["roles/logging.logWriter"]'
    plan = {"resource_changes": [rc(addr, "google_project_iam_member", after={"role": "roles/logging.logWriter"})],
            "configuration": {"root_module": {"resources": [
                {"address": "google_project_iam_member.node_roles",
                 "expressions": {"member": {"references": ["google_service_account.node.email"]}}}]}}}
    assert guard.evaluate_plan(plan, 0, 100) == []
    typed = {"resource_changes": plan["resource_changes"],
             "configuration": {"root_module": {"resources": [
                 {"address": "google_project_iam_member.node_roles", "expressions": {"member": {"references": []}}}]}}}
    assert any("member must be a service account" in x for x in guard.evaluate_plan(typed, 0, 100))


def test_guard_blocks_regions_outside_the_allowlist(monkeypatch):
    monkeypatch.delenv("AGENTOPS_ALLOWED_REGIONS", raising=False)
    ok = {"resource_changes": [rc("b", "google_storage_bucket", after={"location": "ASIA-SOUTH1"}),
                               rc("v", "google_compute_instance", after={"zone": "asia-south1-a"}),
                               rc("k", "google_kms_key_ring", after={"location": "global"}),
                               rc("u", "google_cloud_run_v2_service", after={"location": None})]}
    assert guard.evaluate_plan(ok, 0, 100) == []
    bad = {"resource_changes": [rc("b", "google_storage_bucket", after={"location": "US"}),
                                rc("v", "google_compute_instance", after={"zone": "us-central1-a"})]}
    out = guard.evaluate_plan(bad, 0, 100)
    assert len(out) == 2 and all("allowed regions (asia-south1, asia-south2)" in x for x in out)
    monkeypatch.setenv("AGENTOPS_ALLOWED_REGIONS", "")
    assert guard.evaluate_plan(bad, 0, 100) == []  # an empty setting lifts the limit


def test_guard_sql_deletion_protection():
    plan = {"resource_changes": [rc("s", "google_sql_database_instance", after={"deletion_protection": True})]}
    assert any("deletion_protection" in x for x in guard.evaluate_plan(plan, 0, 100))


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(dep.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(dep.audit.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(obs.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(dep.estimate_cost.__globals__["config"], "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTOPS_SANDBOX_PROJECT", "sandbox-test")
    d = tmp_path / "r1"
    d.mkdir()
    (d / "main.tf").write_text(GOOD)
    calls = []

    def fake_tf(args, cwd, timeout=900):
        calls.append(args[0])
        if args[0] == "show":
            return subprocess.CompletedProcess(args, 0, json.dumps({"resource_changes": [rc("n", "google_compute_network")]}), "")
        (cwd / "tfplan").write_bytes(b"plan-bytes")
        return subprocess.CompletedProcess(args, 0, "ok", "")
    monkeypatch.setattr(dep, "run_tf", fake_tf)
    monkeypatch.setattr(obs, "run_tf", fake_tf)
    return d, calls


def test_refuses_platform_project(run, monkeypatch):
    monkeypatch.setenv("AGENTOPS_SANDBOX_PROJECT", "gcp-agentops-platform")
    assert dep.plan_terraform("r1")["status"] == "refused"
    assert dep.apply_plan("r1")["status"] == "refused"


def test_plan_blocks_insecure_terraform(run):
    from tests.test_security_rules import BAD
    (run[0] / "main.tf").write_text(BAD)
    assert dep.plan_terraform("r1")["status"] == "blocked"
    assert "plan" not in run[1]


def test_apply_requires_approval_and_detects_tampering(run):
    d, calls = run
    assert dep.plan_terraform("r1")["status"] == "planned"
    assert dep.apply_plan("r1")["status"] == "refused" and "apply" not in calls
    ok, _ = approval.write_approval(d)
    assert ok
    (d / "extra.tf").write_text('resource "google_compute_network" "x" {\n name = "x"\n}\n')  # change after approval
    r = dep.apply_plan("r1")
    assert r["status"] == "refused" and "stale" in r["reason"] and "apply" not in calls


def test_approved_apply_then_observe(run):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    assert dep.apply_plan("r1")["status"] == "applied" and "apply" in calls
    assert dep.apply_plan("r1")["status"] == "refused"  # no double apply
    audit_lines = (d.parent / "audit.jsonl").read_text().splitlines()
    assert {json.loads(x)["event"] for x in audit_lines} >= {"planned", "applied"}


def test_cannot_approve_failed_plan(run):
    d, _ = run
    dep.plan_terraform("r1")
    s = json.loads((d / "plan_summary.json").read_text())
    s["guard_passed"] = False
    (d / "plan_summary.json").write_text(json.dumps(s))
    assert approval.write_approval(d)[0] is False


def test_deployer_agents_have_no_destroy_or_approve_tool():
    from agents.deployer.agent import deployer_applier, deployer_planner
    assert {t.__name__ for t in deployer_planner.tools} == {"plan_terraform"}
    assert {t.__name__ for t in deployer_applier.tools} == {"apply_plan"}


def test_observer_requires_applied(run):
    assert obs.check_deployment("r1")["healthy"] is False


def test_guard_blocks_wrong_project():
    plan = {"resource_changes": [rc("n", "google_compute_network", after={"project": "gcp-agentops-platform"})]}
    v = guard.evaluate_plan(plan, 0, 100, "sandbox-test")
    assert any("not the sandbox" in x for x in v)
    ok = {"resource_changes": [rc("n", "google_compute_network", after={"project": "sandbox-test"})]}
    assert guard.evaluate_plan(ok, 0, 100, "sandbox-test") == []


def test_run_tf_overrides_project_env(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw["env"])
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "gcp-agentops-platform")
    monkeypatch.setenv("AGENTOPS_SANDBOX_PROJECT", "sandbox-test")
    monkeypatch.setattr(dep.subprocess, "run", fake_run)
    dep.run_tf(["version"], __import__("pathlib").Path("."))
    assert seen["GOOGLE_CLOUD_PROJECT"] == seen["GOOGLE_PROJECT"] == "sandbox-test"


def test_observer_flags_resource_in_wrong_project(run, monkeypatch):
    d, _ = run
    (d / "APPLIED.json").write_text("{}")
    state = {"values": {"root_module": {"resources": [
        {"address": "google_compute_network.v", "type": "google_compute_network",
         "values": {"project": "gcp-agentops-platform"}}]}}}

    def fake_tf(args, cwd, timeout=900):
        return subprocess.CompletedProcess(args, 0, json.dumps(state) if args[0] == "show" else "", "")
    monkeypatch.setattr(obs, "run_tf", fake_tf)
    r = obs.check_deployment("r1")
    assert r["healthy"] is False and r["wrong_project"]


def test_observer_healthy_in_sandbox(run, monkeypatch):
    d, _ = run
    (d / "APPLIED.json").write_text("{}")
    state = {"values": {"root_module": {"resources": [
        {"address": "a", "type": "google_compute_network", "values": {"project": "sandbox-test"}}]}}}

    def fake_tf(args, cwd, timeout=900):
        return subprocess.CompletedProcess(args, 0, json.dumps(state) if args[0] == "show" else "", "")
    monkeypatch.setattr(obs, "run_tf", fake_tf)
    assert obs.check_deployment("r1")["healthy"] is True


def test_audit_warns_on_failure(tmp_path, monkeypatch, capsys):
    import sys
    import types

    from agents.common import audit as a
    monkeypatch.setattr(a.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTOPS_AUDIT_TABLE", "p.d.t")

    def boom(*args, **kwargs):
        raise RuntimeError("no access")
    fake = types.ModuleType("bigquery")
    fake.Client = boom
    cloud = types.ModuleType("google.cloud")
    cloud.bigquery = fake
    monkeypatch.setitem(sys.modules, "google.cloud", cloud)
    monkeypatch.setitem(sys.modules, "google.cloud.bigquery", fake)
    row = a.record("x", "r1")
    assert "bq_error" in row
    assert "[audit warning]" in capsys.readouterr().err


def test_observer_ignores_data_sources(run, monkeypatch):
    d, _ = run
    (d / "APPLIED.json").write_text("{}")
    state = {"values": {"root_module": {"resources": [
        {"address": "a", "mode": "managed", "type": "google_compute_network", "values": {"project": "sandbox-test"}},
        {"address": "data.google_project.p", "mode": "data", "type": "google_project", "values": {"project_id": "other"}}]}}}

    def fake_tf(args, cwd, timeout=900):
        return subprocess.CompletedProcess(args, 0, json.dumps(state) if args[0] == "show" else "", "")
    monkeypatch.setattr(obs, "run_tf", fake_tf)
    r = obs.check_deployment("r1")
    assert r["healthy"] is True and r["resources_in_state"] == 1 and "google_project" not in r["by_type"]


def _stale_then_replan(d, calls, plan_changes, apply_results, monkeypatch):
    state = {"n": 0}

    def fake_tf(args, cwd, timeout=900):
        calls.append(args[0])
        if args[0] == "show":
            return subprocess.CompletedProcess(args, 0, json.dumps({"resource_changes": plan_changes()}), "")
        if args[0] == "apply":
            r = apply_results[min(state["n"], len(apply_results) - 1)]
            state["n"] += 1
            return subprocess.CompletedProcess(args, r[0], r[1], r[2])
        (cwd / "tfplan").write_bytes(b"plan-bytes")
        return subprocess.CompletedProcess(args, 0, "ok", "")
    monkeypatch.setattr(dep, "run_tf", fake_tf)


def test_stale_plan_is_replanned_within_approval(run, monkeypatch):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    stale = (1, "", "Error: Saved plan is stale")
    _stale_then_replan(d, calls, lambda: [rc("n", "google_compute_network")], [stale, (0, "done", "")], monkeypatch)
    r = dep.apply_plan("r1")
    assert r["status"] == "applied" and calls.count("apply") == 2 and "planned again" in r["note"]


def test_stale_plan_with_new_changes_is_refused(run, monkeypatch):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    stale = (1, "", "Error: Saved plan is stale")
    _stale_then_replan(d, calls, lambda: [rc("n", "google_compute_network"), rc("other", "google_compute_network")],
                       [stale, (0, "done", "")], monkeypatch)
    r = dep.apply_plan("r1")
    assert r["status"] == "error" and "not approved" in r["reason"] and calls.count("apply") == 1


def test_already_exists_error_gets_a_hint(run, monkeypatch):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    _stale_then_replan(d, calls, lambda: [rc("n", "google_compute_network")],
                       [(1, "", "Error 409: Requested entity already exists")], monkeypatch)
    r = dep.apply_plan("r1")
    assert r["status"] == "error" and "KMS" in r["hint"]


def test_failed_apply_marks_run_partial_and_can_be_destroyed(run, monkeypatch):
    from agents.deployer import teardown as td
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    _stale_then_replan(d, calls, lambda: [rc("n", "google_compute_network")], [(1, "", "Error: boom")], monkeypatch)
    assert dep.apply_plan("r1")["status"] == "error"
    assert (d / "APPLY_FAILED.json").exists()
    monkeypatch.setattr(td, "run_tf", lambda *a, **k: subprocess.CompletedProcess(a, 0, "destroyed", ""))
    assert td.destroy_run("r1")["status"] == "destroyed"
    assert (d / "DESTROYED.json").exists() and not (d / "APPLY_FAILED.json").exists()


def test_new_plan_clears_old_approval(run):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    assert (d / "APPROVAL.json").exists()
    dep.plan_terraform("r1")
    assert not (d / "APPROVAL.json").exists()


def test_live_run_limit_blocks_the_next_deploy(run, monkeypatch):
    d, calls = run
    monkeypatch.setenv("AGENTOPS_MAX_LIVE_RUNS", "2")
    for name in ("a", "b"):
        (d.parent / name).mkdir()
        (d.parent / name / "APPLIED.json").write_text("{}")
    dep.plan_terraform("r1")
    approval.write_approval(d)
    r = dep.apply_plan("r1")
    assert r["status"] == "refused" and "limit 2" in r["reason"] and "apply" not in calls
    (d.parent / "b" / "APPLIED.json").unlink()
    assert dep.apply_plan("r1")["status"] == "applied"


def test_transient_google_errors_are_retried(run, monkeypatch):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    monkeypatch.setattr(dep, "TRANSIENT_WAIT_SECONDS", 0)
    flaky = (1, "", 'Error: Error retrieving IAM policy for pubsub subscription "x": googleapi: Error 404: Resource not found')
    _stale_then_replan(d, calls, lambda: [rc("n", "google_compute_network")], [flaky, (0, "done", "")], monkeypatch)
    r = dep.apply_plan("r1")
    assert r["status"] == "applied" and calls.count("apply") == 2 and "retried 1" in r["note"]


def test_a_blocked_retry_is_explained(run, monkeypatch):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    monkeypatch.setattr(dep, "TRANSIENT_WAIT_SECONDS", 0)
    flaky = (1, "", "Error: Error retrieving IAM policy for pubsub subscription \"x\": Error 404: Resource not found")
    _stale_then_replan(d, calls, lambda: [rc("n", "google_compute_network")], [flaky], monkeypatch)
    monkeypatch.setattr(dep, "_replan_within_approval", lambda *a, **k: (None, "it contains changes that were not approved: x."))
    r = dep.apply_plan("r1")
    assert r["status"] == "error" and "retry could not run" in r["retry_note"] and "not approved" in r["retry_note"]


def test_real_errors_are_not_retried(run, monkeypatch):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    monkeypatch.setattr(dep, "TRANSIENT_WAIT_SECONDS", 0)
    bad = (1, "", "Error: Error 403: Permission denied on resource")
    _stale_then_replan(d, calls, lambda: [rc("n", "google_compute_network")], [bad], monkeypatch)
    r = dep.apply_plan("r1")
    assert r["status"] == "error" and calls.count("apply") == 1


def test_existing_resources_are_adopted_instead_of_failing(run, monkeypatch):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    summary = json.loads((d / "plan_summary.json").read_text(encoding="utf-8"))
    summary["resources"]["changes"] = [{"address": "google_pubsub_topic.t", "type": "google_pubsub_topic",
                                        "actions": ["create"], "name": "my-topic"}]
    (d / "plan_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    conflict = (1, "", 'Error: Error 409: Resource already exists\\n\\n  with google_pubsub_topic.t,\\n  on main.tf line 3')
    state = {"n": 0}
    imported = []

    def fake_tf(args, cwd, timeout=900):
        calls.append(args[0])
        if args[0] == "import":
            imported.append(args[-1])
            return subprocess.CompletedProcess(args, 0, "imported", "")
        if args[0] == "show":
            rcs = [rc("t", "google_pubsub_topic", {"name": "my-topic"})]
            rcs[0]["address"] = "google_pubsub_topic.t"
            rcs[0]["change"]["actions"] = ["update"]
            return subprocess.CompletedProcess(args, 0, json.dumps({"resource_changes": rcs}), "")
        if args[0] == "apply":
            state["n"] += 1
            return subprocess.CompletedProcess(args, *(conflict if state["n"] == 1 else (0, "done", "")))
        (cwd / "tfplan").write_bytes(b"plan-bytes")
        return subprocess.CompletedProcess(args, 0, "ok", "")
    monkeypatch.setattr(dep, "run_tf", fake_tf)
    r = dep.apply_plan("r1")
    assert r["status"] == "applied" and imported and imported[0].endswith("/topics/my-topic") and "adopted" in r["note"]


def test_stale_private_services_connection_gets_a_clear_hint(run, monkeypatch):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    bad = (1, "", "Error: Cannot modify allocated ranges in CreateConnection. Existing allocated IP ranges: [x]")
    _stale_then_replan(d, calls, lambda: [rc("n", "google_compute_network")], [bad], monkeypatch)
    r = dep.apply_plan("r1")
    assert r["status"] == "error" and "unique VPC name" in r["hint"]


def test_redis_is_allowed_and_must_be_destroyable():
    from agents.deployer.guard import ALLOWED_TYPES, evaluate_plan

    assert "google_redis_instance" in ALLOWED_TYPES
    plan = {"resource_changes": [{"address": "google_redis_instance.r", "type": "google_redis_instance", "mode": "managed",
                                  "change": {"actions": ["create"], "after": {"name": "r", "deletion_protection": True}}}]}
    assert any("deletion_protection" in v for v in evaluate_plan(plan, 10, 275.0, "p"))
    plan["resource_changes"][0]["change"]["after"]["deletion_protection"] = False
    assert not any("deletion_protection" in v for v in evaluate_plan(plan, 10, 275.0, "p"))


def test_apply_marks_the_run_live_before_terraform_starts_and_clears_it_after(run, monkeypatch):
    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)
    seen = {}
    original = dep.run_tf

    def spy(args, cwd, timeout=900):
        if args[0] == "apply":
            seen["marker"] = (d / "APPLYING.json").exists()
            seen["live"] = "r1" in dep.live_runs()
        return original(args, cwd, timeout)
    monkeypatch.setattr(dep, "run_tf", spy)
    assert dep.apply_plan("r1")["status"] == "applied"
    assert seen == {"marker": True, "live": True}
    assert not (d / "APPLYING.json").exists() and (d / "APPLIED.json").exists()


def test_a_restart_during_apply_leaves_a_run_the_platform_can_clean_up(run, monkeypatch):
    """The server dies in the middle of terraform apply: no APPLIED or APPLY_FAILED file is ever written."""
    from agents.deployer import reaper, teardown as td
    from ui import actions

    d, calls = run
    dep.plan_terraform("r1")
    approval.write_approval(d)

    def die(args, cwd, timeout=900):
        if args[0] == "apply":
            raise KeyboardInterrupt  # stands in for the process being killed
        return subprocess.CompletedProcess(args, 0, "ok", "")
    monkeypatch.setattr(dep, "run_tf", die)
    with pytest.raises(KeyboardInterrupt):
        dep.apply_plan("r1")
    assert (d / "APPLYING.json").exists() and not (d / "APPLIED.json").exists()
    assert "r1" in dep.live_runs() and actions.run_status(d) == "partial"
    assert reaper.live_since(d) is not None
    monkeypatch.setattr(td, "run_tf", lambda *a, **k: subprocess.CompletedProcess(a, 0, "destroyed", ""))
    assert td.destroy_run("r1")["status"] == "destroyed"
    assert (d / "DESTROYED.json").exists() and "r1" not in dep.live_runs()
