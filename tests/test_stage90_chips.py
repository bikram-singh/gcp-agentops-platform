"""The six chips added in stage90: allow-list, costs, reviewer rules and the chip list stay in step."""
import re
from pathlib import Path

import yaml

from agents.deployer import guard
from agents.security_reviewer.rules import review_directory

NEW_TYPES = {
    "google_monitoring_uptime_check_config", "google_monitoring_dashboard", "google_compute_instance_template",
    "google_compute_region_instance_group_manager", "google_compute_region_health_check", "google_compute_region_backend_service",
    "google_compute_forwarding_rule", "google_compute_network_peering", "google_network_connectivity_hub",
    "google_network_connectivity_spoke",
}
NEW_CHIPS = ["Streaming ingest", "Monitoring", "3-tier app", "MIG + ILB", "VPC peering", "NCC (hub and spoke)"]
ROOT = Path(__file__).resolve().parents[1]


def _fails(tmp_path, hcl):
    (tmp_path / "main.tf").write_text(hcl)
    return {f["rule"] for f in review_directory(tmp_path)["findings"] if f["severity"] == "FAIL"}


def test_new_types_and_api_are_allowed_and_priced():
    assert NEW_TYPES <= guard.ALLOWED_TYPES
    assert "networkconnectivity.googleapis.com" in guard.ALLOWED_APIS
    data = yaml.safe_load(open(ROOT / "policies" / "cost_assumptions.yaml", encoding="utf-8"))
    assert NEW_TYPES <= set(data["resources"]) | set(data["free_types"])


def test_every_new_chip_is_listed_once_with_an_eval_case():
    src = (ROOT / "ui" / "app.py").read_text(encoding="utf-8")
    for name in NEW_CHIPS:
        assert src.count(f"['{name}',") == 1, name
    ids = {c["id"] for c in yaml.safe_load(open(ROOT / "evals" / "cases.yaml", encoding="utf-8"))["cases"]}
    assert {"streaming-ingest", "monitoring-pack", "three-tier-app", "mig-ilb", "vpc-peering", "ncc-hub-spoke"} <= ids


def test_chip_requests_match_their_eval_cases():
    src = (ROOT / "ui" / "app.py").read_text(encoding="utf-8")
    chips = dict(re.findall(r"\['([^']+)','([^']+)'\]", src))
    cases = {c["id"]: c["request"] for c in yaml.safe_load(open(ROOT / "evals" / "cases.yaml", encoding="utf-8"))["cases"]}
    pairs = {"Streaming ingest": "streaming-ingest", "Monitoring": "monitoring-pack", "3-tier app": "three-tier-app",
             "MIG + ILB": "mig-ilb", "VPC peering": "vpc-peering", "NCC (hub and spoke)": "ncc-hub-spoke"}
    for chip, case in pairs.items():
        assert chips[chip] == cases[case], chip


def test_instance_template_with_public_ip_or_default_account_fails(tmp_path):
    bad = ('resource "google_compute_instance_template" "t" {\n name = "t"\n machine_type = "e2-micro"\n'
           ' network_interface {\n  network = "n"\n  access_config {}\n }\n}\n')
    assert {"VM-PUBLIC-IP", "VM-DEFAULT-SA"} <= _fails(tmp_path, bad)


def test_safe_instance_template_passes(tmp_path):
    good = ('resource "google_compute_instance_template" "t" {\n name = "t"\n machine_type = "e2-micro"\n'
            ' network_interface {\n  network = "n"\n }\n service_account {\n  email = google_service_account.s.email\n }\n'
            ' shielded_instance_config {\n  enable_secure_boot = true\n }\n}\n')
    assert not _fails(tmp_path, good) & {"VM-PUBLIC-IP", "VM-DEFAULT-SA"}


def test_external_forwarding_rule_fails_and_internal_passes(tmp_path):
    ext = 'resource "google_compute_forwarding_rule" "f" {\n name = "f"\n backend_service = "b"\n}\n'
    assert "LB-EXTERNAL" in _fails(tmp_path, ext)
    internal = ('resource "google_compute_forwarding_rule" "f" {\n name = "f"\n load_balancing_scheme = "INTERNAL"\n'
                ' backend_service = "b"\n}\n')
    assert "LB-EXTERNAL" not in _fails(tmp_path, internal)


def test_peering_must_be_ordered(tmp_path):
    bad = ('resource "google_compute_network_peering" "a" {\n name = "a"\n network = "x"\n peer_network = "y"\n}\n'
           'resource "google_compute_network_peering" "b" {\n name = "b"\n network = "y"\n peer_network = "x"\n}\n')
    assert "PEERING-ORDER" in _fails(tmp_path, bad)
    good = bad.replace('name = "b"', 'name = "b"\n depends_on = [google_compute_network_peering.a]')
    assert "PEERING-ORDER" not in _fails(tmp_path, good)


def test_ncc_spoke_needs_hub_global_location_and_a_vpc(tmp_path):
    bad = 'resource "google_network_connectivity_spoke" "s" {\n name = "s"\n location = "asia-south1"\n}\n'
    assert {"NCC-HUB", "NCC-LOCATION", "NCC-SPOKE-TARGET"} <= _fails(tmp_path, bad)
    good = ('resource "google_network_connectivity_spoke" "s" {\n name = "s"\n location = "global"\n'
            ' hub = google_network_connectivity_hub.h.id\n linked_vpc_network {\n  uri = google_compute_network.n.self_link\n }\n'
            ' depends_on = [google_project_service.ncc]\n}\n')
    assert not _fails(tmp_path, good) & {"NCC-HUB", "NCC-LOCATION", "NCC-SPOKE-TARGET", "API-ORDER"}


def test_bigquery_subscription_waits_for_the_service_agent_grant(tmp_path):
    bad = ('resource "google_pubsub_subscription" "s" {\n name = "s"\n topic = "t"\n bigquery_config {\n  table = "p.d.t"\n }\n}\n')
    assert "BQ-SUB-ORDER" in _fails(tmp_path, bad)
    good = bad.replace('name = "s"', 'name = "s"\n depends_on = [google_bigquery_dataset_iam_member.editor]')
    assert "BQ-SUB-ORDER" not in _fails(tmp_path, good)


def test_prompt_recipes_exist_for_every_new_chip():
    from agents.terraform_generator.prompts import GENERATOR_INSTRUCTION as g
    for key in ("Streaming ingest", "Monitoring pack", "Three-tier app", "MIG + ILB", "VPC peering", "Network Connectivity Center"):
        assert key in g, key
    assert '\\"monitoring.googleapis.com/uptime_check/check_passed\\"' in g


def test_cloud_run_direct_vpc_egress_is_refused_and_a_connector_passes(tmp_path):
    bad = ('resource "google_cloud_run_v2_service" "s" {\n name = "s"\n template {\n  vpc_access {\n   network_interfaces {\n    network = "n"\n   }\n  }\n }\n}\n')
    assert "RUN-DIRECT-EGRESS" in _fails(tmp_path, bad)
    good = ('resource "google_cloud_run_v2_service" "s" {\n name = "s"\n template {\n  vpc_access {\n   connector = "c"\n   egress = "PRIVATE_RANGES_ONLY"\n  }\n }\n}\n')
    assert "RUN-DIRECT-EGRESS" not in _fails(tmp_path, good)


def test_connector_names_are_limited_to_25_characters(tmp_path):
    long = 'resource "google_vpc_access_connector" "c" {\n name = "a-very-long-connector-name-that-fails"\n}\n'
    (tmp_path / "main.tf").write_text(long)
    assert any(f["rule"] == "NAME-LENGTH" or "25" in f.get("message", "") for f in review_directory(tmp_path)["findings"])


def test_out_of_scope_is_never_a_run_id():
    from agents.terraform_generator.tools import write_terraform_files
    res = write_terraform_files("OUT_OF_SCOPE", {"main.tf": ""})
    assert res["status"] == "error" and "not a run_id" in res["error"]


def test_a_slow_subnet_release_gives_a_clear_message_and_a_longer_retry(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agents.deployer import teardown
    d = tmp_path / "r1"
    d.mkdir()
    (d / "APPLIED.json").write_text("{}")
    monkeypatch.setattr(teardown.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(teardown, "sandbox_project", lambda: "sandbox-x")
    err = "Error 400: subnetwork is already being used by 'addresses/serverless-ipv4-cloudrun-1', resourceInUseByAnotherResource"
    monkeypatch.setattr(teardown, "run_tf", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr=err))
    res = teardown.destroy_run("r1")
    assert res["status"] == "error" and res["retry_minutes"] == 30 and "free VPC and subnet" in res["reason"]


def test_architect_knows_every_new_service_and_never_calls_it_undeployable():
    from agents.architect.prompts import ARCHITECT_INSTRUCTION as a
    for word in ("Cloud Tasks", "Firestore", "Network Connectivity Center", "VPC peering", "uptime checks", "managed instance groups", "BigQuery subscriptions"):
        assert word in a, word
    assert "networkconnectivity" in a
