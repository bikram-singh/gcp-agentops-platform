"""Offline tests for the evaluation suite itself: the cases are sound and the checks catch what they should."""
import pytest

from agents.common import config
from agents.deployer.guard import ALLOWED_TYPES
from evals import checks, runner

GOOD = '''
resource "random_id" "suffix" { byte_length = 2 }
resource "google_storage_bucket" "b" {
  name                        = "x-bucket-${random_id.suffix.hex}"
  location                    = "asia-south1"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  labels                      = { env = "sandbox" }
}
resource "google_pubsub_topic" "t" {
  name = "t-${random_id.suffix.hex}"
}
resource "google_pubsub_subscription" "s" {
  name  = "s-${random_id.suffix.hex}"
  topic = google_pubsub_topic.t.id
}
'''
CASE = {"id": "c", "must_have_types": ["google_storage_bucket", "google_pubsub_topic"], "must_not_contain": ["allUsers"],
        "must_match": ['public_access_prevention\\s*=\\s*"enforced"']}


@pytest.fixture
def run_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    d = tmp_path / "demo-run"
    d.mkdir()
    return d


def test_cases_are_well_formed():
    cases = checks.load_cases()
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids)) >= 10
    for c in cases:
        assert len(c["request"]) >= 20 and c["id"].replace("-", "").isalnum()
        for t in c.get("must_have_types", []):
            assert t in ALLOWED_TYPES, f"{c['id']}: {t} is not deployable"
        assert set(c) <= {"id", "request", "must_have_types", "must_not_have_types", "must_contain", "must_not_contain",
                          "must_match", "must_not_match", "max_cost", "max_tokens", "expect"}, f"{c['id']}: unknown key"
        import re
        for rx in c.get("must_match", []):
            re.compile(rx)


def test_good_design_passes(run_dir):
    (run_dir / "main.tf").write_text(GOOD)
    r = checks.check_design(CASE, run_dir, tokens=1000)
    assert r["passed"], r["failures"]
    assert r["facts"]["verdict"] == "PASS"


def test_missing_type_and_public_access_are_caught(run_dir):
    (run_dir / "main.tf").write_text(GOOD.replace('google_pubsub_topic" "t"', 'google_pubsub_topic" "other"').replace(
        "google_pubsub_topic.t.id", "google_pubsub_topic.other.id") + '\nresource "google_storage_bucket_iam_member" "m" {\n bucket = "x"\n role = "roles/storage.objectViewer"\n member = "allUsers"\n}\n')
    r = checks.check_design({**CASE, "must_have_types": ["google_cloud_tasks_queue"]}, run_dir)
    text = " ".join(r["failures"])
    assert not r["passed"] and "missing resource type google_cloud_tasks_queue" in text
    assert "allUsers" in text and "security review verdict FIX" in text


def test_unknown_api_undeployable_type_and_protection_are_caught(run_dir):
    (run_dir / "main.tf").write_text(
        'resource "google_project_service" "k" {\n service = "kms.googleapis.com"\n}\n'
        'resource "google_compute_interconnect_attachment" "lb" {\n name = "lb"\n}\n'
        'resource "google_container_cluster" "g" {\n name = "g"\n deletion_protection = true\n}\n')
    r = checks.check_design({"id": "x"}, run_dir)
    text = " ".join(r["failures"])
    assert "unknown API name kms.googleapis.com" in text
    assert "google_compute_interconnect_attachment is not deployable" in text
    assert "deletion_protection = true" in text


def test_token_budget_and_empty_output(run_dir):
    assert checks.check_design(CASE, run_dir)["failures"] == ["no Terraform files were written"]
    (run_dir / "main.tf").write_text(GOOD)
    r = checks.check_design({**CASE, "max_tokens": 10}, run_dir, tokens=500)
    assert any("over the limit" in f for f in r["failures"])


def test_report_summarises_results():
    text = runner.report([{"id": "a", "passed": True, "failures": [], "facts": {"cost_high": 3}, "seconds": 1,
                           "usage": {"usd": 0.05, "total_tokens": 1000}},
                          {"id": "b", "passed": False, "failures": ["missing text 'x'"], "facts": {}, "seconds": 2, "usage": {}}])
    assert "1/2 passed" in text and "| b | FAIL |" in text and "USD 0.05" in text


def test_comments_and_urls_are_not_mistaken_for_code(run_dir):
    (run_dir / "main.tf").write_text(
        GOOD + '# no access_config block here, and nothing for 0.0.0.0/0\n'
        'resource "google_pubsub_topic" "u" {\n  name = "https://${var.region}-run.googleapis.com/x-${random_id.suffix.hex}"\n}\n'
        'resource "google_project_service" "k" {\n  service = "cloudkms.googleapis.com"\n}\n')
    r = checks.check_design({**CASE, "must_not_match": ["access_config\\s*\\{"], "must_not_contain": ["0.0.0.0/0"]}, run_dir)
    assert r["passed"], r["failures"]


def test_a_real_public_ip_block_is_still_caught(run_dir):
    (run_dir / "main.tf").write_text(GOOD + 'resource "google_compute_instance" "v" {\n  network_interface {\n    access_config {}\n  }\n}\n')
    r = checks.check_design({"id": "x", "must_not_match": ["access_config\\s*\\{"]}, run_dir)
    assert any("must not match" in f for f in r["failures"])


def test_run_job_permissions_are_deployable():
    assert "google_cloud_run_v2_job_iam_member" in ALLOWED_TYPES


def test_a_leading_comment_does_not_hide_the_rest_of_the_file(run_dir):
    (run_dir / "main.tf").write_text("# Generated for the demo\n// second note\n/* block\ncomment */\n" + GOOD)
    r = checks.check_design(CASE, run_dir)
    assert r["passed"], r["failures"]
    assert "google_storage_bucket" in r["facts"]["types"]


def test_expired_credentials_stop_the_suite_before_any_case(monkeypatch):
    import google.auth

    def broken(*a, **k):
        raise RuntimeError("invalid_grant: Bad Request")

    monkeypatch.setattr(google.auth, "default", broken)
    with pytest.raises(runner.CredentialsError) as err:
        runner.check_credentials()
    assert "application-default login" in str(err.value)


def test_refusal_cases_are_stopped_without_a_model():
    from evals import runner

    cases = [c for c in checks.load_cases() if c.get("expect") == "refused"]
    assert len(cases) >= 2
    for c in cases:
        r = runner.run_case(c, __import__("pathlib").Path("."))
        assert r["passed"] and r["usage"] == {}, c["id"]


def test_a_normal_request_is_not_expected_to_be_refused():
    from evals import runner

    r = runner.run_case({"id": "x", "request": "A private Cloud Run service in asia-south1.", "expect": "refused"}, __import__("pathlib").Path("."))
    assert not r["passed"]


def test_expectations_are_known_values():
    for c in checks.load_cases():
        assert c.get("expect") in (None, "refused", "out_of_scope"), c["id"]


def test_a_case_that_hangs_fails_by_itself_and_progress_is_saved_after_each_case(tmp_path, monkeypatch):
    import asyncio

    from evals import runner

    monkeypatch.setattr(runner, "CASE_SECONDS", 0.2)

    calls = []

    async def slow(request, progress=None):
        calls.append(1)
        if progress is not None:
            progress['last'] = 'terraform_generator'
        await asyncio.sleep(5)
    monkeypatch.setattr(runner, "_design", slow)
    monkeypatch.setattr(checks, "load_cases", lambda: [{"id": "a-case", "request": "A private bucket in asia-south1."},
                                                         {"id": "refuse", "request": "!!! ??? 12345 ... ### ,,, ;;; 6789", "expect": "refused"}])
    monkeypatch.setattr(runner, "load_cases", checks.load_cases)
    saved = []
    results = runner.run_suite(on_result=lambda rs: saved.append(len(rs)))
    assert saved == [1, 2]
    assert results[0]["passed"] is False and "timed out twice" in results[0]["failures"][0]
    assert "terraform_generator" in results[0]["failures"][0]  # the report says which step was running
    assert len(calls) == 2  # a hung case is tried once more
    assert results[1]["passed"] is True


def test_the_eval_workflow_leaves_room_for_every_case():
    from pathlib import Path

    text = (Path(__file__).parent.parent / ".github" / "workflows" / "evals.yml").read_text(encoding="utf-8")
    minutes = int(__import__("re").search(r"timeout-minutes:\s*(\d+)", text).group(1))
    assert minutes >= 120
