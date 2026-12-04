import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from agents.common import config, hosting
from agents.deployer import tools as dep
from agents.deployer.approval import plan_fingerprint
from agents.security_reviewer.rules import review_directory
from ui.app import app

H = {"X-AgentOps-Action": "1"}
HOST = "agentops.gcpcloudhub.in"
AUD = "/projects/123/locations/asia-south1/services/agentops-ui"


@pytest.fixture
def hosted(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTOPS_UI_ACTIONS", "true")
    monkeypatch.setenv("AGENTOPS_DEPLOY_ENABLED", "true")
    monkeypatch.setenv("AGENTOPS_ALLOWED_HOSTS", HOST)
    monkeypatch.setenv("AGENTOPS_IAP_AUDIENCE", AUD)
    monkeypatch.setenv("AGENTOPS_ALLOWED_USERS", "admin@gcpcloudhub.in")
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    return TestClient(app, base_url=f"https://{HOST}"), tmp_path


def _fake_verify(email, err=""):
    return lambda token, audience: ((email, "") if email else (None, err or "bad"))


def test_hosted_requires_iap_identity(hosted, monkeypatch):
    c, _ = hosted
    assert c.get("/api/runs", headers=H).status_code == 403  # no IAP header at all
    monkeypatch.setattr(hosting, "verify_iap_jwt", _fake_verify(None, "bad signature"))
    r = c.get("/api/runs", headers={**H, "x-goog-iap-jwt-assertion": "x"})
    assert r.status_code == 403 and "could not be verified" in r.json()["detail"]


def test_hosted_allows_only_listed_users_and_records_them(hosted, monkeypatch):
    c, base = hosted
    monkeypatch.setattr(hosting, "verify_iap_jwt", _fake_verify("someone@else.com"))
    hdr = {**H, "x-goog-iap-jwt-assertion": "x"}
    assert c.get("/api/runs", headers=hdr).status_code == 403
    monkeypatch.setattr(hosting, "verify_iap_jwt", _fake_verify("admin@gcpcloudhub.in"))
    assert c.get("/api/runs", headers=hdr).status_code == 200
    # approval records the signed-in user, not the OS user
    d = base / "r1"
    d.mkdir()
    (d / "main.tf").write_text("# x\n")
    summary = {"run_id": "r1", "project": "gcp-agentops-sandbox", "planned_at": "t", "guard_passed": True,
               "violations": [], "resources": {"total": 1, "by_type": {}}, "cost": {"low": 0, "high": 1, "cap": 100},
               "fingerprint": plan_fingerprint(d)}
    (d / "plan_summary.json").write_text(json.dumps(summary))
    assert c.post("/api/actions/r1/approve", json={"confirm": "r1"}, headers=hdr).status_code == 200
    assert json.loads((d / "APPROVAL.json").read_text())["approved_by"] == "admin@gcpcloudhub.in"
    assert "admin@gcpcloudhub.in" in (base / "audit.jsonl").read_text()


def test_hosted_rejects_other_hosts_and_old_endpoint(hosted, monkeypatch):
    c, _ = hosted
    monkeypatch.setattr(hosting, "verify_iap_jwt", _fake_verify("admin@gcpcloudhub.in"))
    hdr = {**H, "x-goog-iap-jwt-assertion": "x"}
    other = TestClient(app, base_url="https://evil.example.com")
    assert other.get("/api/runs", headers=hdr).status_code == 403
    assert c.post("/api/run", json={"request": "a" * 20}).status_code == 403  # unguarded design-only route is closed


def test_backend_file_written_only_when_bucket_set(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTOPS_STATE_BUCKET", raising=False)
    assert hosting.write_backend(tmp_path, "r1") is False and not (tmp_path / "_backend.tf").exists()
    monkeypatch.setenv("AGENTOPS_STATE_BUCKET", "my-bucket")
    assert hosting.write_backend(tmp_path, "r1") is True
    text = (tmp_path / "_backend.tf").read_text()
    assert 'bucket = "my-bucket"' in text and 'prefix = "tfstate/r1"' in text


def test_security_review_handles_backend_file(monkeypatch, tmp_path):
    (tmp_path / "main.tf").write_text('resource "random_id" "suffix" {\n byte_length = 2\n}\nresource "google_pubsub_topic" "t" {\n  name = "x-${random_id.suffix.hex}"\n  labels = { app = "a" }\n}\n')
    monkeypatch.setenv("AGENTOPS_STATE_BUCKET", "b")
    assert hosting.write_backend(tmp_path, "r1") is True
    res = review_directory(tmp_path)
    assert res["parse_errors"] == []
    assert res["verdict"] == "PASS"


def test_terraform_data_kept_local_and_reinit_after_restart(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTOPS_TF_LOCAL_DIR", str(tmp_path / "tf"))
    monkeypatch.setenv("AGENTOPS_SANDBOX_PROJECT", "sandbox-test")
    run = tmp_path / "out" / "r1"
    run.mkdir(parents=True)
    env = hosting.tf_env(run)
    assert env["TF_DATA_DIR"].endswith("r1") and "plugin-cache" in env["TF_PLUGIN_CACHE_DIR"]
    assert hosting.needs_init(run) is True  # fresh container: no local Terraform data yet

    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd[1])
        if cmd[1] == "init":  # init creates the local data
            (tmp_path / "tf" / "data" / "r1" / "providers").mkdir(parents=True, exist_ok=True)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    dep.run_tf(["plan", "-out=x"], run)
    assert calls == ["init", "plan"]  # rebuilt first
    calls.clear()
    dep.run_tf(["show", "-json"], run)
    assert calls == ["show"]  # already initialised: no repeat init


def test_local_mode_unchanged(monkeypatch, tmp_path):
    for k in ("AGENTOPS_TF_LOCAL_DIR", "AGENTOPS_STATE_BUCKET", "AGENTOPS_IAP_AUDIENCE"):
        monkeypatch.delenv(k, raising=False)
    assert hosting.tf_env(tmp_path) == {} and hosting.needs_init(tmp_path) is False
    assert hosting.write_backend(tmp_path, "r") is False


def test_mode_shows_signed_in_user(hosted, monkeypatch):
    c, _ = hosted
    monkeypatch.setattr(hosting, "verify_iap_jwt", _fake_verify("admin@gcpcloudhub.in"))
    m = c.get("/api/mode", headers={"x-goog-iap-jwt-assertion": "x"}).json()
    assert m["hosted"] is True and m["user"] == "admin@gcpcloudhub.in"
    assert c.get("/api/mode").json()["user"] is None


def test_hosted_terraform_runs_in_local_copy_and_syncs_back(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTOPS_TF_LOCAL_DIR", str(tmp_path / "tf"))
    run = tmp_path / "out" / "r1"
    run.mkdir(parents=True)
    (run / "main.tf").write_text("a\n")
    seen = {}

    def fake_run(cmd, **kw):
        cwd = kw["cwd"]
        seen["cwd"] = cwd
        seen["copied"] = (cwd / "main.tf").read_text()
        (cwd / "tfplan").write_text("plan")
        (cwd / ".terraform.lock.hcl").write_text("lock")
        (cwd / "main.tf").write_text("a\nformatted\n")  # like terraform fmt
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    hosting.run_terraform(["plan"], run, {}, 10)
    assert seen["cwd"] != run and "work" in str(seen["cwd"]) and seen["copied"] == "a\n"
    assert (run / "tfplan").read_text() == "plan" and (run / ".terraform.lock.hcl").read_text() == "lock"
    assert (run / "main.tf").read_text() == "a\nformatted\n"


def test_terraform_bills_the_sandbox_not_the_platform_project(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTOPS_SANDBOX_PROJECT", "sandbox-test")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "platform-test")
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw.get("env") or {})
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    dep.run_tf(["version"], tmp_path)
    assert seen["GOOGLE_BILLING_PROJECT"] == "sandbox-test" and seen["USER_PROJECT_OVERRIDE"] == "true"
    assert seen["GOOGLE_CLOUD_PROJECT"] == "sandbox-test"
