"""Coverage for the wider set of deployable GCP resource types."""
from pathlib import Path

import yaml

from agents.deployer import guard
from agents.security_reviewer import rules
from agents.security_reviewer.rules import review_directory

ASSUMPTIONS = Path(__file__).resolve().parents[1] / "policies" / "cost_assumptions.yaml"


def rc(addr, rtype, after=None, actions=("create",)):
    return {"address": addr, "type": rtype, "change": {"actions": list(actions), "after": after or {}}}


def review(tmp_path, text):
    (tmp_path / "main.tf").write_text(text)
    return review_directory(tmp_path)


def ids(result, severity=None):
    return {f["rule"] for f in result["findings"] if severity in (None, f["severity"])}


def test_every_allowed_type_has_a_price_or_is_free():
    data = yaml.safe_load(open(ASSUMPTIONS, encoding="utf-8"))
    known = set(data["resources"]) | set(data["free_types"])
    assert sorted(guard.ALLOWED_TYPES - known) == []


def test_common_services_are_allowed():
    for t in ("google_storage_bucket", "google_pubsub_topic", "google_cloud_run_v2_service", "google_container_cluster",
              "google_artifact_registry_repository", "google_compute_instance", "google_bigquery_dataset"):
        assert t in guard.ALLOWED_TYPES


def test_load_balancer_and_other_unlisted_types_stay_blocked():
    plan = {"resource_changes": [rc("lb", "google_compute_forwarding_rule"), rc("fn", "google_cloudfunctions2_function")]}
    v = guard.evaluate_plan(plan, 10, 100)
    assert len(v) == 2 and all("allowlist" in x for x in v)


def test_deletion_protection_blocks_destroyable_sandbox():
    plan = {"resource_changes": [
        rc("gke", "google_container_cluster", {"deletion_protection": True}),
        rc("bq", "google_bigquery_table", {"deletion_protection": True}),
        rc("run", "google_cloud_run_v2_service", {"deletion_protection": True}),
        rc("ok", "google_cloud_run_v2_job", {"deletion_protection": False}),
    ]}
    v = guard.evaluate_plan(plan, 10, 100)
    assert len(v) == 3 and all("deletion_protection" in x for x in v)


def test_gke_must_be_private(tmp_path):
    bad = 'resource "google_container_cluster" "c" {\n name = "c"\n enable_autopilot = true\n}\n'
    assert "GKE-PRIVATE" in ids(review(tmp_path, bad), "FAIL")


def test_private_autopilot_gke_passes_gke_rules(tmp_path):
    good = ('resource "google_container_cluster" "c" {\n name = "c"\n enable_autopilot = true\n'
            ' private_cluster_config {\n  enable_private_nodes = true\n }\n}\n')
    res = review(tmp_path, good)
    assert not ids(res) & {"GKE-PRIVATE", "GKE-WORKLOAD-IDENTITY"}


def test_vm_public_ip_and_default_service_account_fail(tmp_path):
    bad = ('resource "google_compute_instance" "vm" {\n name = "v"\n network_interface {\n  network = "n"\n  access_config {}\n }\n}\n')
    res = review(tmp_path, bad)
    assert {"VM-PUBLIC-IP", "VM-DEFAULT-SA"} <= ids(res, "FAIL")


def test_vm_with_own_service_account_and_no_external_ip(tmp_path):
    good = ('resource "google_compute_instance" "vm" {\n name = "v"\n network_interface {\n  network = "n"\n }\n'
            ' service_account {\n  email = google_service_account.s.email\n  scopes = ["cloud-platform"]\n }\n'
            ' shielded_instance_config {\n  enable_secure_boot = true\n }\n labels = { app = "agentops" }\n}\n')
    res = review(tmp_path, good)
    assert not ids(res) & {"VM-PUBLIC-IP", "VM-DEFAULT-SA", "VM-SHIELDED"}


def test_external_address_fails_internal_passes(tmp_path):
    assert "PUBLIC-IP" in ids(review(tmp_path, 'resource "google_compute_address" "a" {\n name = "a"\n}\n'), "FAIL")
    assert "PUBLIC-IP" not in ids(review(tmp_path, 'resource "google_compute_address" "a" {\n name = "a"\n address_type = "INTERNAL"\n}\n'))


def test_public_iam_on_new_types_is_blocked(tmp_path):
    bad = ('resource "google_artifact_registry_repository_iam_member" "m" {\n role = "roles/artifactregistry.reader"\n member = "allUsers"\n}\n'
           'resource "google_pubsub_topic_iam_member" "p" {\n role = "roles/pubsub.publisher"\n member = "allAuthenticatedUsers"\n}\n')
    assert "PUBLIC-IAM" in ids(review(tmp_path, bad), "FAIL")


def test_public_dns_zone_warns(tmp_path):
    res = review(tmp_path, 'resource "google_dns_managed_zone" "z" {\n name = "z"\n dns_name = "x.example."\n}\n')
    assert "DNS-PUBLIC" in ids(res, "WARN")


def test_rules_registered():
    names = {r.__name__ for r in rules.RULES}
    assert {"rule_gke", "rule_vm", "rule_external_address", "rule_dns_private"} <= names


def test_generator_prompt_prevents_cloud_run_scaling_drift():
    from agents.terraform_generator.prompts import GENERATOR_INSTRUCTION
    assert "ignore_changes = [scaling]" in GENERATOR_INSTRUCTION


def test_cloud_run_scaling_check(tmp_path):
    from agents.terraform_generator.tools import check_cloud_run_scaling

    bad = 'resource "google_cloud_run_v2_service" "a" {\n  lifecycle {\n    ignore_changes = [\n      template[0].scaling\n    ]\n  }\n}\n'
    none = 'resource "google_cloud_run_v2_service" "b" {\n  name = "x"\n}\n'
    good = 'resource "google_cloud_run_v2_service" "c" {\n  lifecycle { ignore_changes = [scaling] }\n}\n'
    other = 'resource "google_storage_bucket" "d" {\n  name = "x"\n}\n'
    (tmp_path / "bad.tf").write_text(bad)
    assert len(check_cloud_run_scaling(tmp_path)) == 1
    (tmp_path / "bad.tf").write_text(none)
    assert len(check_cloud_run_scaling(tmp_path)) == 1
    (tmp_path / "bad.tf").write_text(good + other)
    assert check_cloud_run_scaling(tmp_path) == []


def test_readonly_lookups_are_allowed_and_not_counted():
    data_rc = {"address": "data.google_storage_project_service_account.gcs_account", "mode": "data",
               "type": "google_storage_project_service_account", "change": {"actions": ["read"], "after": {}}}
    plan = {"resource_changes": [data_rc, rc("b", "google_storage_bucket")]}
    assert guard.evaluate_plan(plan, 1, 100) == []
    assert guard.summarize_plan(plan)["total"] == 1


def test_other_data_sources_and_writes_to_data_stay_blocked():
    other = {"address": "data.google_secret_manager_secret_version.s", "mode": "data",
             "type": "google_secret_manager_secret_version", "change": {"actions": ["read"], "after": {}}}
    v = guard.evaluate_plan({"resource_changes": [other]}, 1, 100)
    assert len(v) == 1 and "not on the allowed lookups" in v[0]
    odd = {"address": "data.google_project.p", "mode": "data", "type": "google_project",
           "change": {"actions": ["create"], "after": {}}}
    assert "only be read" in guard.evaluate_plan({"resource_changes": [odd]}, 1, 100)[0]


def test_api_names_are_checked():
    good = {"resource_changes": [rc("google_project_service.k", "google_project_service",
                                    {"service": "cloudkms.googleapis.com", "project": "p"})]}
    bad = {"resource_changes": [rc("google_project_service.k", "google_project_service",
                                   {"service": "kms.googleapis.com", "project": "p"})]}
    assert guard.evaluate_plan(good, 0, 100, "p") == []
    out = guard.evaluate_plan(bad, 0, 100, "p")
    assert len(out) == 1 and "kms.googleapis.com" in out[0] and "cloudkms" in out[0]


def test_generator_prompt_names_the_kms_api():
    from agents.terraform_generator import prompts
    text = " ".join(str(v) for v in vars(prompts).values() if isinstance(v, str))
    assert "cloudkms.googleapis.com" in text


def test_new_orchestration_and_observability_types_are_allowed():
    for t in ("google_workflows_workflow", "google_cloud_tasks_queue", "google_eventarc_trigger", "google_logging_project_sink",
              "google_monitoring_alert_policy", "google_firestore_database", "google_compute_security_policy"):
        assert t in guard.ALLOWED_TYPES


def test_firestore_must_be_destroyable():
    bad = guard.evaluate_plan({"resource_changes": [rc("fs", "google_firestore_database", {"deletion_policy": "ABANDON"})]}, 10, 100)
    ok = guard.evaluate_plan({"resource_changes": [rc("fs", "google_firestore_database", {"deletion_policy": "DELETE"})]}, 10, 100)
    assert bad and "deletion_policy" in bad[0] and not ok


def test_firestore_and_workflow_rules(tmp_path):
    res = review(tmp_path, 'resource "google_firestore_database" "d" {\n name = "(default)"\n}\n'
                           'resource "google_workflows_workflow" "w" {\n name = "w"\n}\n')
    assert "FIRESTORE-DESTROY" in ids(res, "FAIL") and "RUNS-AS-DEFAULT-SA" in ids(res, "WARN")
