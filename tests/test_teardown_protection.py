"""A delete protection that blocks a destroy is switched off automatically, and only the protected resources are touched."""
import subprocess

from agents.deployer import teardown


def _done(code, out=""):
    return subprocess.CompletedProcess([], code, stdout=out, stderr="")


def test_drop_protection_adds_missing_flag_and_flips_true(tmp_path):
    (tmp_path / "main.tf").write_text(
        'resource "google_workflows_workflow" "w" {\n  name = "x"\n}\n'
        'resource "google_spanner_database" "d" {\n  name = "d"\n  deletion_protection = true\n}\n'
        'resource "google_bigquery_table" "t" {\n  deletion_protection = var.deletion_protection\n}\n')
    assert teardown.drop_protection(tmp_path) is True
    text = (tmp_path / "main.tf").read_text()
    assert text.count("deletion_protection = false") == 3 and "= true" not in text
    assert teardown.drop_protection(tmp_path) is False


def test_blocked_destroy_recovers_with_a_targeted_apply(tmp_path, monkeypatch):
    run = tmp_path / "wf-run"
    run.mkdir()
    (run / "main.tf").write_text('resource "google_workflows_workflow" "w" {\n  name = "x"\n}\n'
                                 'resource "google_service_account" "sa" {\n  account_id = "a"\n}\n')
    (run / "APPLIED.json").write_text("{}")
    monkeypatch.setattr(teardown.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(teardown, "sandbox_project", lambda: "sandbox-proj")
    calls = []
    destroys = iter([_done(1, "Error: cannot destroy workflow without setting deletion_protection=false"), _done(0, "Destroy complete")])

    def fake(args, cwd, timeout=0):
        calls.append(args)
        if args[0] == "destroy":
            return next(destroys)
        if args[0] == "state":
            return _done(0, "google_workflows_workflow.w\ngoogle_service_account.sa\n")
        return _done(0)

    monkeypatch.setattr(teardown, "run_tf", fake)
    res = teardown.destroy_run("wf-run")
    assert res["status"] == "destroyed"
    applies = [c for c in calls if c[0] == "apply"]
    assert len(applies) == 1 and "-target=google_workflows_workflow.w" in applies[0]
    assert not any("google_service_account" in a for a in applies[0])
    assert (run / "DESTROYED.json").exists()


def test_unreadable_dataflow_job_is_taken_out_of_the_state_then_destroy_continues(tmp_path, monkeypatch):
    run = tmp_path / "df-run"
    run.mkdir()
    (run / "main.tf").write_text('resource "google_dataflow_job" "j" {\n  name = "x"\n}\n')
    (run / "APPLIED.json").write_text("{}")
    monkeypatch.setattr(teardown.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(teardown, "sandbox_project", lambda: "sandbox-proj")
    calls = []
    destroys = iter([_done(1, "Error reading google_dataflow_job.j: Please make sure the service account exists"), _done(0, "Destroy complete")])

    def fake(args, cwd, timeout=0):
        calls.append(args)
        if args[0] == "destroy":
            return next(destroys)
        if args[:2] == ["state", "list"]:
            return _done(0, "google_dataflow_job.j\ngoogle_compute_network.n\n")
        return _done(0)

    monkeypatch.setattr(teardown, "run_tf", fake)
    res = teardown.destroy_run("df-run")
    assert res["status"] == "destroyed"
    assert ["state", "rm", "google_dataflow_job.j"] in calls
    assert (run / "DESTROYED.json").exists()
