"""Real Shared VPC (host + service project): setting, guard, precheck, reviewer rules, chip and eval case stay in step."""
import re
import shutil
from pathlib import Path

import yaml

from agents.common import config
from agents.deployer import guard, tools
from agents.security_reviewer.rules import load_resources, review_directory
from evals import checks

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "stage105" / "svpc"
CHIP = "Shared VPC (host + service project)"


def _plan(directory, host="host-x", svc="svc-x"):
    changes = []
    for r in load_resources(directory)[0]:
        after = {}
        proj = str(r.body.get("project", ""))
        if proj:
            after["project"] = svc if "service_project_id" in proj else host
        if r.type == "google_project_service":
            after["service"] = str(r.body["service"]).strip('"')
        if r.type == "google_compute_subnetwork_iam_member":
            after["role"] = "roles/compute.networkUser"
            after["member"] = "serviceAccount:x@y.iam.gserviceaccount.com"
        if r.type == "google_compute_instance":
            after["zone"] = "asia-south1-a"
        elif r.body.get("region"):
            after["region"] = "asia-south1"
        changes.append({"address": f"{r.type}.{r.name}", "type": r.type, "mode": "managed",
                        "change": {"actions": ["create"], "after": after}})
    return {"resource_changes": changes}


def _fails(directory):
    return {f["rule"] for f in review_directory(directory)["findings"] if f["severity"] == "FAIL"}


def test_fixture_passes_reviewer_and_eval_case(monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(FIX.parent))
    cases = {c["id"]: c for c in yaml.safe_load(open(ROOT / "evals" / "cases.yaml", encoding="utf-8"))["cases"]}
    assert checks.check_design(cases["shared-vpc-service-project"], FIX)["failures"] == []
    assert _fails(FIX) == set()


def test_chip_matches_eval_case():
    src = (ROOT / "ui" / "app.py").read_text(encoding="utf-8")
    chips = dict(re.findall(r"\['([^']+)','([^']+)'\]", src))
    cases = {c["id"]: c for c in yaml.safe_load(open(ROOT / "evals" / "cases.yaml", encoding="utf-8"))["cases"]}
    assert chips[CHIP] == cases["shared-vpc-service-project"]["request"]
    assert f'"{CHIP}"' in src


def test_guard_allows_service_project_only_for_the_narrow_types():
    assert guard.evaluate_plan(_plan(FIX), 50, 5000, project="host-x", service_project="svc-x") == []
    # without a configured service project the same plan is refused
    assert guard.evaluate_plan(_plan(FIX), 50, 5000, project="host-x")
    bad = _plan(FIX)
    bad["resource_changes"].append({"address": "google_storage_bucket.b", "type": "google_storage_bucket", "mode": "managed",
                                    "change": {"actions": ["create"], "after": {"project": "svc-x", "location": "asia-south1"}}})
    assert any("service project" in v for v in guard.evaluate_plan(bad, 50, 5000, project="host-x", service_project="svc-x"))


def test_project_args_only_for_designs_that_declare_the_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOPS_SERVICE_PROJECT", "svc-x")
    plain = tmp_path / "a"; plain.mkdir(); (plain / "main.tf").write_text('variable "project_id" { type = string }\n')
    assert tools.project_args(plain, "host-x") == ["-var", "project_id=host-x"]
    assert tools.project_args(FIX, "host-x") == ["-var", "project_id=host-x", "-var", "service_project_id=svc-x"]
    monkeypatch.delenv("AGENTOPS_SERVICE_PROJECT")
    assert tools.project_args(FIX, "host-x") == ["-var", "project_id=host-x"]


def test_precheck_reports_missing_host_and_missing_attachment():
    class R:
        def __init__(self, code, body): self.status_code, self._b = code, body
        def json(self): return self._b
    class S:
        def __init__(self, status, ids): self.status, self.ids = status, ids
        def get(self, url, timeout=0):
            if url.endswith("getXpnResources"):
                return R(200, {"resources": [{"id": i} for i in self.ids]})
            return R(200, {"xpnProjectStatus": self.status})
    assert "not a Shared VPC host" in tools.shared_vpc_problem("h", "s", S("UNSPECIFIED_XPN_PROJECT_STATUS", []))
    assert "not a service project" in tools.shared_vpc_problem("h", "s", S("HOST", ["other"]))
    assert tools.shared_vpc_problem("h", "s", S("HOST", ["s"])) is None

    class Down:
        def get(self, *a, **k): raise OSError("x")
    assert tools.shared_vpc_problem("h", "s", Down()) is None


def test_reviewer_rules(tmp_path):
    text = (FIX / "main.tf").read_text()
    def run(t):
        d = tmp_path / str(abs(hash(t))); d.mkdir(); (d / "main.tf").write_text(t); return _fails(d)
    assert "SVPC-GRANT" in run(re.sub(r'resource "google_compute_subnetwork_iam_member".*?\n}\n', "", text, flags=re.S))
    assert "SVPC-SUBNET" in run(text.replace("subnetwork = google_compute_subnetwork.shared.self_link", 'subnetwork = "typed"'))
    assert "SVPC-GRANT-ORDER" in run(text.replace("google_compute_subnetwork_iam_member.svc_vm, ", ""))
    assert "SVPC-PROJECT" in run(text + '\nresource "google_storage_bucket" "b" {\n project = var.service_project_id\n name = "x"\n location = "asia-south1"\n}\n')
