import json
from datetime import datetime, timedelta, timezone

from agents.common import config
from agents.deployer import labels, orphans

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def test_label_value_is_a_valid_gcp_label():
    assert labels.label_value("VM-Priv_F357") == "vm-priv_f357"
    assert len(labels.label_value("x" * 100)) == 63


def test_labels_override_file_written_once(tmp_path):
    labels.write_labels(tmp_path, "Run-1")
    f = tmp_path / labels.FILE
    text = f.read_text()
    assert 'provider "google"' in text and '"agentops-run" = "run-1"' in text
    assert f.name.endswith("_override.tf")  # Terraform merges it into the generator's provider block
    mtime = f.stat().st_mtime_ns
    labels.write_labels(tmp_path, "Run-1")
    assert f.stat().st_mtime_ns == mtime


class FakeSession:
    def __init__(self, results, code=200):
        self.results, self.code = results, code
        self.params = None

    def get(self, url, params=None, timeout=0):
        self.params = params

        class R:
            status_code = self.code

            def json(_):
                return {"results": self.results}
        return R()


def asset(run, name, minutes_ago, kind="compute.googleapis.com/Instance"):
    t = (NOW - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")
    return {"assetType": kind, "name": f"//compute.googleapis.com/projects/p/zones/z/instances/{name}", "location": "asia-south1-a",
            "labels": {"agentops-run": run}, "updateTime": t}


def test_only_old_resources_of_runs_that_are_gone_are_reported():
    s = FakeSession([asset("live1", "a", 600), asset("gone1", "b", 600), asset("gone2", "c", 5)])
    res = orphans.find_orphans("p", {"live1"}, NOW, session=s)
    assert res["status"] == "ok" and res["checked"] == 3
    assert [o["name"] for o in res["orphans"]] == ["b"]  # live run skipped, recent change inside the grace period skipped
    assert s.params["query"] == "labels.agentops-run:*"


def test_failed_scan_is_not_reported_as_clean():
    res = orphans.find_orphans("p", set(), NOW, session=FakeSession([], code=403))
    assert res["status"] == "unavailable" and "403" in res["reason"]


def test_scan_saves_result_and_audits(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(orphans.audit.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTOPS_SANDBOX_PROJECT", "sandbox-x")
    res = orphans.scan(find=lambda p, live: {"status": "ok", "orphans": [{"run": "r"}], "checked": 4})
    assert res["checked_at"] and orphans.last_scan()["orphans"] == [{"run": "r"}]
    events = [json.loads(x)["event"] for x in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert events == ["orphan_scan"]


def test_last_scan_before_any_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    assert orphans.last_scan()["status"] == "never"


def test_scan_without_sandbox_project_says_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(orphans.audit.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.delenv("AGENTOPS_SANDBOX_PROJECT", raising=False)
    assert orphans.scan()["status"] == "unavailable"


LOCKED = """
Error: Error acquiring the state lock

Lock Info:
  ID:        1796394242948861
  Path:      gs://b/tfstate/x/default.tflock
  Operation: OperationTypeApply
  Created:   2026-12-04 14:24:02.886891827 +0000 UTC
"""


def test_stale_lock_is_recognised_only_when_old():
    from agents.deployer.tools import stale_lock_id

    old = datetime(2026, 12, 4, 16, 10, tzinfo=timezone.utc)
    recent = datetime(2026, 12, 4, 14, 40, tzinfo=timezone.utc)
    assert stale_lock_id(LOCKED, old) == "1796394242948861"
    assert stale_lock_id(LOCKED, recent) is None
    assert stale_lock_id("some other error", old) is None


def test_run_tf_releases_a_stale_lock_and_retries_once(tmp_path, monkeypatch):
    import subprocess

    from agents.deployer import tools

    calls = []

    def once(args, cwd, timeout=900):
        calls.append(args[0])
        if calls.count("destroy") == 1:
            return subprocess.CompletedProcess(args, 1, "", LOCKED)
        return subprocess.CompletedProcess(args, 0, "done", "")

    def tf(args, cwd, env, timeout):
        calls.append(args[0])
        assert args == ["force-unlock", "-force", "1796394242948861"]
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(tools, "_run_tf_once", once)
    monkeypatch.setattr(tools.hosting, "run_terraform", tf)
    monkeypatch.setattr(tools.audit.config, "OUTPUT_DIR", str(tmp_path))
    res = tools.run_tf(["destroy"], tmp_path)
    assert res.returncode == 0 and calls == ["destroy", "force-unlock", "destroy"]
