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
    plan = {"resource_changes": [rc("lb", "google_compute_interconnect_attachment"), rc("df", "google_datastream_stream")]}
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


# ---- load balancer, Spanner, Functions, VPN, Filestore, GKE pools, Certificate Manager ----
NEW_TYPES = {
    "google_compute_region_network_endpoint_group", "google_compute_backend_service", "google_compute_url_map",
    "google_compute_target_http_proxy", "google_compute_target_https_proxy", "google_compute_global_forwarding_rule",
    "google_certificate_manager_certificate", "google_spanner_instance", "google_spanner_database",
    "google_cloudfunctions2_function", "google_filestore_instance", "google_compute_ha_vpn_gateway", "google_spanner_database_iam_member",
    "google_compute_vpn_tunnel", "google_compute_router_peer",
}


def test_new_types_are_allowed_and_priced():
    assert NEW_TYPES <= guard.ALLOWED_TYPES


def test_spanner_filestore_deletion_protection_and_region():
    plan = {"resource_changes": [
        rc("db", "google_spanner_database", {"deletion_protection": True}),
        rc("fs", "google_filestore_instance", {"deletion_protection_enabled": True, "location": "asia-south1-a"}),
        rc("sp", "google_spanner_instance", {"config": "regional-us-central1"}),
    ]}
    v = guard.evaluate_plan(plan, 10, 500, regions=("asia-south1",))
    assert sum("deletion_protection" in x for x in v) == 2
    assert any("config 'regional-us-central1'" in x for x in v)


def test_certificatemanager_spanner_file_apis_are_known():
    for a in ("certificatemanager.googleapis.com", "spanner.googleapis.com", "file.googleapis.com"):
        assert a in guard.ALLOWED_APIS


def test_archive_file_is_an_allowed_lookup():
    plan = {"resource_changes": [{"address": "data.archive_file.src", "type": "archive_file", "mode": "data",
                                  "change": {"actions": ["read"], "after": {}}}]}
    assert guard.evaluate_plan(plan, 0, 100) == []


def test_archive_file_must_be_inline_and_relative(tmp_path):
    bad = 'data "archive_file" "s" {\n type = "zip"\n source_dir = "/etc"\n output_path = "/tmp/x.zip"\n}\n'
    r = review(tmp_path, bad)
    assert {"ARCHIVE-LOCAL", "ARCHIVE-PATH"} <= ids(r, "FAIL")


def test_archive_provider_allowed(tmp_path):
    ok = 'terraform {\n required_providers {\n  archive = { source = "hashicorp/archive" }\n }\n}\n'
    assert "PROVIDER-ALLOWLIST" not in ids(review(tmp_path, ok))


def test_lb_armor_rules(tmp_path):
    tf = '''
resource "google_compute_backend_service" "b" {
  name = "b-${random_id.suffix.hex}"
}
resource "google_compute_global_forwarding_rule" "f" {
  name = "f-${random_id.suffix.hex}"
  port_range = "80"
}
resource "google_compute_security_policy" "p" {
  name = "p-${random_id.suffix.hex}"
}
'''
    assert "LB-HTTP" in ids(review(tmp_path, tf), "WARN")
    assert "ARMOR-QUOTA" in ids(review(tmp_path, tf), "FAIL")


def test_spanner_database_must_not_have_protection(tmp_path):
    tf = 'resource "google_spanner_database" "d" {\n name = "d-${random_id.suffix.hex}"\n}\n'
    assert "SPANNER-DESTROY" in ids(review(tmp_path, tf), "FAIL")
    ok = 'resource "google_spanner_database" "d" {\n name = "d-${random_id.suffix.hex}"\n deletion_protection = false\n}\n'
    assert "SPANNER-DESTROY" not in ids(review(tmp_path, ok))


def test_function_rules(tmp_path):
    tf = '''
resource "google_cloudfunctions2_function" "f" {
  name = "f-${random_id.suffix.hex}"
  service_config {
    max_instance_count = 1
  }
}
resource "google_cloudfunctions2_function_iam_member" "pub" {
  member = "allUsers"
  role = "roles/cloudfunctions.invoker"
}
'''
    r = review(tmp_path, tf)
    assert "FUNC-PUBLIC" in ids(r, "FAIL")
    assert {"FUNC-DEFAULT-SA", "FUNC-INGRESS"} <= ids(r, "WARN")


def test_filestore_and_vpn_rules(tmp_path):
    tf = '''
resource "google_filestore_instance" "fs" {
  name = "fs-${random_id.suffix.hex}"
}
resource "google_compute_ha_vpn_gateway" "g" {
  name = "g-${random_id.suffix.hex}"
}
resource "google_compute_vpn_tunnel" "t" {
  name = "t-${random_id.suffix.hex}"
  ike_version = 1
  shared_secret = "hunter2hunter2"
}
'''
    r = review(tmp_path, tf)
    assert {"FILESTORE-NETWORK", "VPN-NETWORK", "HARDCODED-SECRET"} <= ids(r, "FAIL")
    assert "VPN-IKE" in ids(r, "WARN")


def test_gke_node_pool_hardening_warns(tmp_path):
    tf = 'resource "google_container_node_pool" "np" {\n name = "np-${random_id.suffix.hex}"\n node_count = 5\n}\n'
    assert {"GKE-POOL-MGMT", "GKE-POOL-METADATA", "GKE-POOL-SIZE"} <= ids(review(tmp_path, tf), "WARN")


def test_new_prices_cover_hourly_resources():
    data = yaml.safe_load(open(ASSUMPTIONS, encoding="utf-8"))
    for t in ("google_spanner_instance", "google_filestore_instance", "google_compute_vpn_tunnel",
              "google_compute_global_forwarding_rule"):
        assert data["resources"][t]["always_on"] is True


def test_well_formed_new_resources_pass_every_fail_rule(tmp_path):
    tf = '''
resource "random_id" "suffix" { byte_length = 2 }
resource "google_compute_security_policy" "p" {
  name = "p-${random_id.suffix.hex}"
  rule {
    priority = 1000
    action = "deny(403)"
    match { expr { expression = "evaluatePreconfiguredWaf('xss-v33-stable')" } }
  }
  rule {
    priority = 2147483647
    action = "allow"
    match {
      versioned_expr = "SRC_IPS_V1"
      config { src_ip_ranges = ["*"] }
    }
  }
}
resource "google_cloud_run_v2_service" "svc" {
  name = "svc-${random_id.suffix.hex}"
  ingress = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
}
resource "google_compute_region_network_endpoint_group" "neg" {
  name = "neg-${random_id.suffix.hex}"
  network_endpoint_type = "SERVERLESS"
}
resource "google_compute_backend_service" "b" {
  name = "b-${random_id.suffix.hex}"
  security_policy = google_compute_security_policy.p.id
}
resource "google_spanner_database" "d" {
  name = "d-${random_id.suffix.hex}"
  deletion_protection = false
}
resource "google_filestore_instance" "fs" {
  name = "fs-${random_id.suffix.hex}"
  deletion_protection_enabled = false
  networks {
    network = google_compute_network.v.name
    modes = ["MODE_IPV4"]
  }
}
resource "google_compute_ha_vpn_gateway" "g" {
  name = "g-${random_id.suffix.hex}"
  network = google_compute_network.v.id
}
resource "google_container_node_pool" "np" {
  name = "np-${random_id.suffix.hex}"
  node_count = 1
  management {
    auto_repair = true
    auto_upgrade = true
  }
  node_config {
    service_account = "x"
    workload_metadata_config { mode = "GKE_METADATA" }
  }
}
'''
    r = review(tmp_path, tf)
    bad = [f for f in r["findings"] if f["severity"] == "FAIL" and f["rule"] in {
        "SPANNER-DESTROY", "FILESTORE-NETWORK", "FILESTORE-DESTROY", "VPN-NETWORK",
        "GKE-POOL-MGMT", "UNIQUE-NAME"}]
    assert bad == []
    warn = ids(r, "WARN")
    assert not ({"GKE-POOL-MGMT", "GKE-POOL-METADATA", "GKE-POOL-SIZE"} & warn)


# ---- guard against "type not on the allowlist" surprises for every service the platform advertises ----
# Each service lists the Terraform types a model may reasonably write for it, including the helper and IAM resources around it.
SERVICE_TYPES = {
    "load balancer + Cloud Armor": [
        "google_compute_global_address", "google_compute_region_network_endpoint_group", "google_compute_backend_service",
        "google_compute_url_map", "google_compute_target_http_proxy", "google_compute_target_https_proxy",
        "google_compute_global_forwarding_rule", "google_compute_managed_ssl_certificate", "google_compute_health_check",
        "google_compute_security_policy", "google_compute_security_policy_rule", "google_compute_ssl_policy",
        "google_cloud_run_v2_service", "google_cloud_run_v2_service_iam_member", "google_cloud_run_service_iam_member",
        "google_service_account", "google_project_service"],
    "Certificate Manager": [
        "google_certificate_manager_dns_authorization", "google_certificate_manager_certificate",
        "google_certificate_manager_certificate_map", "google_certificate_manager_certificate_map_entry",
        "google_dns_managed_zone", "google_dns_record_set"],
    "Cloud Spanner": [
        "google_spanner_instance", "google_spanner_database", "google_spanner_database_iam_member",
        "google_spanner_instance_iam_member", "google_service_account", "google_project_iam_member"],
    "Cloud Functions gen2": [
        "google_cloudfunctions2_function", "google_cloudfunctions2_function_iam_member", "google_storage_bucket",
        "google_storage_bucket_object", "google_storage_bucket_iam_member", "google_service_account",
        "google_project_iam_member", "google_cloud_run_service_iam_member", "google_pubsub_topic", "google_eventarc_trigger",
        "google_artifact_registry_repository"],
    "HA VPN": [
        "google_compute_network", "google_compute_subnetwork", "google_compute_router", "google_compute_ha_vpn_gateway",
        "google_compute_vpn_tunnel", "google_compute_router_interface", "google_compute_router_peer",
        "google_compute_firewall", "google_compute_route", "random_password"],
    "GKE Standard": [
        "google_container_cluster", "google_container_node_pool", "google_compute_network", "google_compute_subnetwork",
        "google_service_account", "google_project_iam_member", "google_compute_router", "google_compute_router_nat"],
    "Filestore": [
        "google_filestore_instance", "google_compute_network", "google_compute_global_address",
        "google_service_networking_connection", "google_compute_instance"],
}
SERVICE_APIS = ("certificatemanager", "spanner", "file", "cloudfunctions", "cloudbuild", "artifactregistry", "run", "eventarc",
                "compute", "container", "servicenetworking", "storage", "iam", "pubsub", "dns", "networkservices", "networksecurity")


def test_every_type_a_service_may_need_is_allowed_and_priced():
    data = yaml.safe_load(open(ASSUMPTIONS, encoding="utf-8"))
    known = set(data["resources"]) | set(data["free_types"])
    for service, types in SERVICE_TYPES.items():
        missing = [t for t in types if t not in guard.ALLOWED_TYPES]
        unpriced = [t for t in types if t not in known]
        assert not missing, f"{service}: not on the allowlist: {missing}"
        assert not unpriced, f"{service}: no price entry: {unpriced}"


def test_apis_for_the_new_services_are_allowed():
    for name in SERVICE_APIS:
        assert f"{name}.googleapis.com" in guard.ALLOWED_APIS, name


def test_every_type_named_in_the_prompts_is_deployable():
    """If a prompt tells the model to use a type, the guard must accept it, or the run is blocked after the model complied."""
    import re

    from agents.architect.prompts import ARCHITECT_INSTRUCTION
    from agents.terraform_generator.prompts import GENERATOR_INSTRUCTION

    named = set(re.findall(r"\bgoogle_[a-z0-9_]+\b", GENERATOR_INSTRUCTION + ARCHITECT_INSTRUCTION))
    assert sorted(named - guard.ALLOWED_TYPES - guard.ALLOWED_DATA_TYPES) == []


def test_every_eval_case_type_is_deployable():
    cases = yaml.safe_load(open(Path(__file__).resolve().parents[1] / "evals" / "cases.yaml", encoding="utf-8"))
    cases = cases["cases"] if isinstance(cases, dict) else cases
    wanted = {t for c in cases for t in c.get("must_have_types", [])}
    assert sorted(wanted - guard.ALLOWED_TYPES) == []


def test_new_service_regions_pass_the_region_check():
    plan = {"resource_changes": [
        rc("n", "google_compute_region_network_endpoint_group", {"region": "asia-south1"}),
        rc("c", "google_certificate_manager_certificate", {"location": "global"}),
        rc("f", "google_filestore_instance", {"location": "asia-south1-a"}),
        rc("s", "google_spanner_instance", {"config": "regional-asia-south1"}),
        rc("v", "google_compute_ha_vpn_gateway", {"region": "asia-south1"}),
        rc("fn", "google_cloudfunctions2_function", {"location": "asia-south1"}),
        rc("b", "google_compute_backend_service", {}),
    ]}
    assert guard.evaluate_plan(plan, 10, 500, regions=("asia-south1",)) == []


def test_spanner_display_name_and_database_name_limits(tmp_path):
    tf = '''
resource "google_spanner_instance" "i" {
  name = "inst-${random_id.suffix.hex}"
  display_name = "Regional Asia-South1 Spanner Instance"
}
resource "google_spanner_database" "d" {
  name = "a-very-long-database-name-for-spanner-${random_id.suffix.hex}"
  deletion_protection = false
}
resource "google_service_account" "s" {
  account_id = "sa-a-very-long-service-account-name-${random_id.suffix.hex}"
}
'''
    r = review(tmp_path, tf)
    bad = [f["resource"] for f in r["findings"] if f["rule"] == "NAME-LENGTH"]
    assert sorted(bad) == ["google_service_account.s", "google_spanner_database.d", "google_spanner_instance.i"]


def test_short_names_pass_the_length_rule(tmp_path):
    tf = '''
resource "google_spanner_instance" "i" {
  name = "inst-${random_id.suffix.hex}"
  display_name = "Spanner demo"
}
resource "google_spanner_database" "d" {
  name = "db-${random_id.suffix.hex}"
  deletion_protection = false
}
'''
    assert "NAME-LENGTH" not in ids(review(tmp_path, tf))


def test_spanner_cmek_needs_the_service_agent(tmp_path):
    base = '''
resource "google_spanner_database" "d" {
  name = "db-${random_id.suffix.hex}"
  deletion_protection = false
  encryption_config {
    kms_key_name = "k"
  }
}
'''
    assert "SPANNER-CMEK-AGENT" in ids(review(tmp_path, base), "FAIL")
    ok = base + 'resource "google_project_service_identity" "spanner" {\n service = "spanner.googleapis.com"\n}\n'
    assert "SPANNER-CMEK-AGENT" not in ids(review(tmp_path, ok))


def test_service_identity_is_allowed():
    assert "google_project_service_identity" in guard.ALLOWED_TYPES


# ---- golden patterns: what the generator is told to write must pass every FAIL rule ----
GOLDEN_FUNCTION = '''
resource "random_id" "suffix" { byte_length = 2 }
resource "google_project_service" "apis" {
  for_each = toset(["cloudfunctions.googleapis.com", "cloudbuild.googleapis.com"])
  service  = each.key
  disable_on_destroy = false
}
resource "google_service_account" "fn_run" {
  account_id = "fn-run-${random_id.suffix.hex}"
}
resource "google_service_account" "fn_build" {
  account_id = "fn-build-${random_id.suffix.hex}"
}
resource "google_project_iam_member" "fn_build" {
  project = var.project_id
  role    = "roles/cloudbuild.builds.builder"
  member  = "serviceAccount:${google_service_account.fn_build.email}"
}
resource "google_storage_bucket" "src" {
  name = "${var.project_id}-src-${random_id.suffix.hex}"
  location = var.region
  uniform_bucket_level_access = true
  public_access_prevention = "enforced"
  force_destroy = true
}
resource "google_cloudfunctions2_function" "f" {
  name = "fn-${random_id.suffix.hex}"
  location = var.region
  build_config {
    runtime = "python312"
    entry_point = "greet"
    service_account = google_service_account.fn_build.id
    source {
      storage_source {
        bucket = google_storage_bucket.src.name
        object = "x.zip"
      }
    }
  }
  service_config {
    service_account_email = google_service_account.fn_run.email
    ingress_settings = "ALLOW_INTERNAL_ONLY"
    max_instance_count = 1
  }
  depends_on = [google_project_service.apis, google_project_iam_member.fn_build]
}
'''

GOLDEN_SPANNER = '''
resource "random_id" "suffix" { byte_length = 2 }
resource "google_project_service" "apis" {
  service = "spanner.googleapis.com"
  disable_on_destroy = false
}
resource "google_spanner_instance" "i" {
  name = "sp-${random_id.suffix.hex}"
  config = "regional-asia-south1"
  display_name = "Spanner demo"
  processing_units = 100
  edition = "STANDARD"
  force_destroy = true
  default_backup_schedule_type = "NONE"
  depends_on = [google_project_service.apis]
}
resource "google_spanner_database" "d" {
  instance = google_spanner_instance.i.name
  name = "db-${random_id.suffix.hex}"
  deletion_protection = false
}
'''


def _fails(tmp_path, tf):
    return {f["rule"] for f in review(tmp_path, tf)["findings"] if f["severity"] == "FAIL"}


def test_golden_function_passes(tmp_path):
    assert _fails(tmp_path, GOLDEN_FUNCTION) == set()


def test_function_without_build_sa_fails(tmp_path):
    bad = GOLDEN_FUNCTION.replace("    service_account = google_service_account.fn_build.id\n", "")
    assert "FUNC-BUILD-SA" in _fails(tmp_path, bad)
    no_grant = GOLDEN_FUNCTION.replace("roles/cloudbuild.builds.builder", "roles/logging.logWriter")
    assert "FUNC-BUILD-SA" in _fails(tmp_path, no_grant)


def test_golden_spanner_passes(tmp_path):
    assert _fails(tmp_path, GOLDEN_SPANNER) == set()


def test_spanner_instance_needs_force_destroy_and_api_order(tmp_path):
    bad = GOLDEN_SPANNER.replace("  force_destroy = true\n", "").replace("  depends_on = [google_project_service.apis]\n", "")
    assert {"SPANNER-DESTROY", "API-ORDER"} <= _fails(tmp_path, bad)


def test_gke_pool_needs_node_roles(tmp_path):
    tf = 'resource "google_container_node_pool" "np" {\n name = "np-${random_id.suffix.hex}"\n node_count = 1\n}\n'
    assert "GKE-NODE-ROLES" in _fails(tmp_path, tf)


def test_apis_and_missing_agent_errors_are_retried():
    from agents.deployer.tools import _TRANSIENT

    for text in ("Service account x does not exist", "API has not been used in project 1 before", "service_disabled"):
        assert any(t in text.lower() for t in _TRANSIENT)


def test_load_balancer_without_armor_passes(tmp_path):
    tf = """
resource "google_compute_backend_service" "b" {
  name = "b-${random_id.suffix.hex}"
}
resource "google_compute_global_forwarding_rule" "f" {
  name = "f-${random_id.suffix.hex}"
  port_range = "80"
}
"""
    assert "ARMOR-QUOTA" not in ids(review(tmp_path, tf), "FAIL")


def test_workflow_must_not_be_protected_in_the_design(tmp_path):
    tf = 'resource "google_workflows_workflow" "w" {\n  name = "w-${random_id.suffix.hex}"\n}\n'
    assert "WORKFLOW-DESTROY" in ids(review(tmp_path, tf), "FAIL")
    ok = tf.replace("}\n", "  deletion_protection = false\n}\n")
    assert "WORKFLOW-DESTROY" not in ids(review(tmp_path, ok), "FAIL")


def test_guard_blocks_a_protected_workflow():
    assert "google_workflows_workflow" in guard.DELETION_PROTECTED_TYPES


GOLDEN_GKE = '''
resource "google_container_cluster" "c" {
  name = "c-${random_id.suffix.hex}"
  location = "${var.region}-a"
  remove_default_node_pool = true
  initial_node_count = 1
  deletion_protection = false
  node_config {
    machine_type = "e2-medium"
    disk_size_gb = 30
    disk_type = "pd-standard"
  }
}
resource "google_container_node_pool" "np" {
  name = "np-${random_id.suffix.hex}"
  cluster = google_container_cluster.c.name
  location = "${var.region}-a"
  node_count = 1
  management {
    auto_repair = true
    auto_upgrade = true
  }
  node_config {
    machine_type = "e2-medium"
    spot = true
    disk_size_gb = 30
    disk_type = "pd-standard"
    workload_metadata_config { mode = "GKE_METADATA" }
  }
}
resource "google_project_iam_member" "n" {
  project = var.project_id
  role = "roles/container.defaultNodeServiceAccount"
  member = "serviceAccount:x"
}
'''


def test_gke_standard_small_zonal_passes_and_default_disks_fail(tmp_path):
    assert not ids(review(tmp_path, GOLDEN_GKE), "FAIL") & {"GKE-DISK", "GKE-ZONAL", "GKE-NODE-ROLES"}
    default_disk = GOLDEN_GKE.replace("    disk_size_gb = 30\n    disk_type = \"pd-standard\"\n", "")
    assert "GKE-DISK" in ids(review(tmp_path, default_disk), "FAIL")
    regional = GOLDEN_GKE.replace('location = "${var.region}-a"\n  remove_default', 'location = var.region\n  remove_default')
    assert "GKE-ZONAL" in ids(review(tmp_path, regional), "FAIL")


def test_gke_autopilot_is_not_held_to_the_standard_disk_rules(tmp_path):
    tf = 'resource "google_container_cluster" "c" {\n  name = "c-${random_id.suffix.hex}"\n  location = var.region\n  enable_autopilot = true\n}\n'
    assert not ids(review(tmp_path, tf), "FAIL") & {"GKE-DISK", "GKE-ZONAL"}
