"""Shared VPC (subnet sharing) chip: allow-list, guard, reviewer rules, fixture, eval cases and the chip stay in step."""
import re
from pathlib import Path

import yaml

from agents.common import config
from agents.deployer import guard
from agents.security_reviewer.rules import load_resources, quick_findings, review_directory
from evals import checks

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "stage104" / "sharedvpc"
CHIP = "Shared VPC (subnet sharing)"


def _cases():
    return {c["id"]: c for c in yaml.safe_load(open(ROOT / "evals" / "cases.yaml", encoding="utf-8"))["cases"]}


def _fails(tmp_path, hcl):
    (tmp_path / "main.tf").write_text(hcl)
    return {f["rule"] for f in review_directory(tmp_path)["findings"] if f["severity"] == "FAIL"}


def test_type_is_allowed_and_free():
    assert "google_compute_subnetwork_iam_member" in guard.ALLOWED_TYPES
    assert "google_compute_shared_vpc_host_project" not in guard.ALLOWED_TYPES
    assert "google_compute_shared_vpc_service_project" not in guard.ALLOWED_TYPES
    assert "google_project" not in guard.ALLOWED_TYPES
    data = yaml.safe_load(open(ROOT / "policies" / "cost_assumptions.yaml", encoding="utf-8"))
    assert "google_compute_subnetwork_iam_member" in data["free_types"]


def test_chip_matches_its_eval_case_and_is_in_a_group():
    src = (ROOT / "ui" / "app.py").read_text(encoding="utf-8")
    chips = dict(re.findall(r"\['([^']+)','([^']+)'\]", src))
    assert chips[CHIP] == _cases()["shared-vpc-subnets"]["request"]
    assert "unsupported-shared-vpc-attach" in _cases()


def test_fixture_satisfies_eval_case_reviewer_and_guard(monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(FIX.parent))
    result = checks.check_design(_cases()["shared-vpc-subnets"], FIX)
    assert result["failures"] == [], result["failures"]
    resources, errors = load_resources(FIX)
    assert not errors and resources
    assert [f for f in quick_findings(FIX) if f["severity"] == "FAIL"] == []
    from tests.test_stage95_chips import _plan_from
    assert guard.evaluate_plan(_plan_from(FIX), 50, 5000, project="sandbox-x") == []


def test_subnet_grant_must_reference_subnet_and_service_account_and_set_region(tmp_path):
    bad = ('resource "google_compute_subnetwork_iam_member" "g" {\n project = "p"\n subnetwork = "typed-name"\n role = "roles/compute.networkUser"\n member = "user:a@b.com"\n}\n')
    assert {"SUBNET-IAM-REF", "SUBNET-IAM-MEMBER", "SUBNET-IAM-REGION"} <= _fails(tmp_path, bad)


def test_real_shared_vpc_host_and_service_project_are_refused(tmp_path):
    bad = ('resource "google_compute_shared_vpc_host_project" "h" {\n project = "p"\n}\n'
           'resource "google_compute_shared_vpc_service_project" "s" {\n host_project = "p"\n service_project = "q"\n}\n')
    assert "TYPE-ALLOWLIST" in _fails(tmp_path, bad)


def test_guard_blocks_a_subnet_grant_to_a_user_or_primitive_role():
    from tests.test_stage95_chips import _plan_from
    import tempfile, shutil
    d = Path(tempfile.mkdtemp())
    shutil.copy(FIX / "main.tf", d / "main.tf")
    text = (d / "main.tf").read_text().replace('"roles/compute.networkUser"', '"roles/editor"', 1)
    (d / "main.tf").write_text(text)
    violations = guard.evaluate_plan(_plan_from(d), 50, 5000, project="sandbox-x")
    assert any("primitive role" in v for v in violations)
