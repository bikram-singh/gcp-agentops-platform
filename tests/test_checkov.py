import json
import stat
import sys

from agents.security_reviewer import checkov
from agents.security_reviewer.rules import review_directory
from tests.test_security_rules import GOOD

FAKE = """#!{py}
import json, sys
print(json.dumps({{"summary": {{"passed": 7, "failed": 2, "checkov_version": "9.9"}}, "results": {{"failed_checks": [
 {{"check_id": "CKV_GCP_2", "check_name": "ssh open", "resource": "google_compute_firewall.x"}},
 {{"check_id": "CKV_GCP_62", "check_name": "Bucket should log access", "resource": "google_storage_bucket.b"}}]}}}}))
sys.exit(1)
"""


def fake_exe(tmp_path, monkeypatch, body=None):
    script = tmp_path / "fake_checkov.py"
    script.write_text((body or FAKE).format(py=sys.executable))
    if sys.platform == "win32":  # a shebang script cannot run on Windows, so go through a .cmd wrapper
        exe = tmp_path / "fake-checkov.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n')
    else:
        exe = script
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("AGENTOPS_CHECKOV", str(exe))
    return exe


def test_missing_checkov_is_reported_not_fatal(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOPS_CHECKOV", str(tmp_path / "nope"))
    monkeypatch.setattr(checkov, "find_checkov", lambda: None)
    (tmp_path / "main.tf").write_text(GOOD)
    r = review_directory(tmp_path)
    assert r["checkov"]["available"] is False and r["verdict"] == "PASS"


def test_blocking_ids_fail_and_the_rest_warn(tmp_path, monkeypatch):
    fake_exe(tmp_path, monkeypatch)
    d = tmp_path / "run"
    d.mkdir()
    (d / "main.tf").write_text(GOOD)
    r = review_directory(d)
    by_rule = {f["rule"]: f["severity"] for f in r["findings"] if f["rule"].startswith("checkov:")}
    assert by_rule == {"checkov:CKV_GCP_2": "FAIL", "checkov:CKV_GCP_62": "WARN"}
    assert r["verdict"] == "FIX" and r["checkov"]["version"] == "9.9" and r["checkov"]["failed"] == 2


def test_checkov_errors_do_not_break_the_review(tmp_path, monkeypatch):
    fake_exe(tmp_path, monkeypatch, body="#!{py}\nprint('not json')\n")
    d = tmp_path / "run"
    d.mkdir()
    (d / "main.tf").write_text(GOOD)
    r = review_directory(d)
    assert r["verdict"] == "PASS" and r["checkov"]["error"]


def test_policy_lists_the_blocking_ids():
    assert {"CKV_GCP_2", "CKV_GCP_28", "CKV_GCP_60"} <= checkov.policy()["block"]
