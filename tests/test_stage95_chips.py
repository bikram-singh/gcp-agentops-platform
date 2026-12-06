"""The 13 chips added in stage95: allow-list, costs, reviewer rules, recipes, chip list and eval cases stay in step.

tests/fixtures/stage95/<name>/main.tf holds the Terraform each recipe is meant to produce. Every fixture must pass the
reviewer, use only deployable types, be priced, and satisfy its own eval case.
"""
import re
from pathlib import Path

import pytest
import yaml

from agents.common import config
from agents.deployer import guard
from agents.security_reviewer.rules import load_resources, quick_findings, review_directory
from evals import checks

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "stage95"
NEW_TYPES = {
    "google_iam_workload_identity_pool", "google_iam_workload_identity_pool_provider", "google_compute_disk",
    "google_compute_resource_policy", "google_compute_disk_resource_policy_attachment", "google_bigquery_dataset_access",
    "google_bigquery_routine", "google_pubsub_schema", "google_monitoring_custom_service", "google_monitoring_slo",
    "google_healthcare_dataset", "google_healthcare_fhir_store", "google_healthcare_fhir_store_iam_member",
    "google_compute_network_firewall_policy", "google_compute_network_firewall_policy_rule",
    "google_compute_network_firewall_policy_association", "google_clouddeploy_target", "google_clouddeploy_delivery_pipeline",
    "google_logging_project_bucket_config", "google_project_iam_audit_config",
}
CHIP_CASE = {
    "WIF": ("wif-github", "wif"), "Disk snapshot": ("disk-snapshot", "disk"), "BigQuery analytics": ("bigquery-analytics", "bq"),
    "Pub/Sub schema": ("pubsub-schema", "pubsub"), "SLO monitoring": ("slo-monitoring", "slo"), "PSC": ("psc-google-apis", "psc"),
    "Gemini app": ("gemini-app", "gemini"), "Healthcare FHIR": ("healthcare-fhir", "fhir"),
    "Network firewall policy": ("network-firewall-policy", "fwpolicy"), "DNS peering hub": ("dns-peering-hub", "dnspeer"),
    "Cloud Deploy pipeline": ("cloud-deploy-pipeline", "deploy"), "Spot VM + schedule": ("spot-vm-schedule", "spot"),
    "Central audit log": ("central-audit-log", "auditlog"),
}


def _fails(tmp_path, hcl):
    (tmp_path / "main.tf").write_text(hcl)
    return {f["rule"] for f in review_directory(tmp_path)["findings"] if f["severity"] == "FAIL"}


def _cases():
    return {c["id"]: c for c in yaml.safe_load(open(ROOT / "evals" / "cases.yaml", encoding="utf-8"))["cases"]}


def test_new_types_and_apis_are_allowed_and_priced():
    assert NEW_TYPES <= guard.ALLOWED_TYPES
    assert {"sts.googleapis.com", "healthcare.googleapis.com", "clouddeploy.googleapis.com"} <= guard.ALLOWED_APIS
    data = yaml.safe_load(open(ROOT / "policies" / "cost_assumptions.yaml", encoding="utf-8"))
    assert NEW_TYPES <= set(data["resources"]) | set(data["free_types"])


def test_every_chip_is_listed_once_in_the_right_order_with_its_eval_case():
    src = (ROOT / "ui" / "app.py").read_text(encoding="utf-8")
    cases = _cases()
    for chip, (case, _) in CHIP_CASE.items():
        assert src.count(f"['{chip}',") == 1, chip
        assert case in cases, case
    assert src.index("['Central audit log',") < src.index("['Insecure: public bucket',")
    assert src.index("['NCC (hub and spoke)',") < src.index("['WIF',")


def test_chip_requests_match_their_eval_cases():
    src = (ROOT / "ui" / "app.py").read_text(encoding="utf-8")
    chips = dict(re.findall(r"\['([^']+)','([^']+)'\]", src))
    cases = _cases()
    for chip, (case, _) in CHIP_CASE.items():
        assert chips[chip] == cases[case]["request"], chip


@pytest.mark.parametrize("chip", sorted(CHIP_CASE))
def test_fixture_terraform_satisfies_its_eval_case_and_the_reviewer(chip, monkeypatch):
    case_id, folder = CHIP_CASE[chip]
    monkeypatch.setattr(config, "OUTPUT_DIR", str(FIX))
    directory = FIX / folder
    result = checks.check_design(_cases()[case_id], directory)
    assert result["failures"] == [], result["failures"]
    resources, errors = load_resources(directory)
    assert not errors and resources
    assert [f for f in quick_findings(directory) if f["severity"] == "FAIL"] == []


def _plan_from(directory, project="sandbox-x"):
    """A rough terraform plan: the attributes the guard looks at (project and the location keys), resolved from the fixture."""
    changes = []
    for r in load_resources(directory)[0]:
        after = {}
        for key in ("region", "location", "zone"):
            v = r.body.get(key)
            if isinstance(v, list):
                v = v[0]
            if isinstance(v, str):
                v = v.strip('"').replace("${var.region}", "asia-south1")
                if "${" not in v:
                    after[key] = v
        if "project" in r.body:
            after["project"] = project
        if r.type == "google_project_service":
            after["service"] = str(r.body["service"]).strip('"')
        if r.type in ("google_project_iam_member", "google_compute_subnetwork_iam_member"):
            after["role"] = str(r.body["role"]).strip('"')
            after["member"] = "serviceAccount:x@y.iam.gserviceaccount.com"
        changes.append({"address": f"{r.type}.{r.name}", "type": r.type, "mode": "managed",
                        "change": {"actions": ["create"], "after": after}})
    return {"resource_changes": changes}


@pytest.mark.parametrize("folder", sorted(p.name for p in FIX.iterdir()))
def test_the_deploy_guard_accepts_every_fixture(folder):
    assert guard.evaluate_plan(_plan_from(FIX / folder), 50, 500, project="sandbox-x") == []


def test_the_guard_refuses_a_healthcare_dataset_outside_the_allowed_regions():
    plan = {"resource_changes": [{"address": "d", "type": "google_healthcare_dataset", "mode": "managed",
                                  "change": {"actions": ["create"], "after": {"location": "us-central1", "project": "sandbox-x"}}}]}
    assert any("outside the allowed regions" in v for v in guard.evaluate_plan(plan, 1, 100, project="sandbox-x"))


# ---- reviewer rules ----------------------------------------------------------------------------------------------

def test_wif_provider_needs_a_condition_and_the_binding_a_single_repository(tmp_path):
    bad = ('resource "google_iam_workload_identity_pool_provider" "p" {\n workload_identity_pool_provider_id = "github-oidc"\n'
           ' oidc {\n  issuer_uri = "https://token.actions.githubusercontent.com"\n }\n}\n'
           'resource "google_service_account_iam_member" "m" {\n service_account_id = google_service_account.s.name\n'
           ' role = "roles/iam.workloadIdentityUser"\n member = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.p.name}/*"\n}\n')
    assert {"WIF-CONDITION", "WIF-BINDING"} <= _fails(tmp_path, bad)


def test_psc_endpoint_needs_empty_scheme_and_a_name_without_hyphens(tmp_path):
    bad = ('resource "google_compute_global_forwarding_rule" "f" {\n name = "psc-endpoint"\n target = "all-apis"\n'
           ' network = google_compute_network.n.id\n ip_address = google_compute_global_address.a.id\n}\n')
    assert {"PSC-SCHEME", "PSC-NAME"} <= _fails(tmp_path, bad)
    good = bad.replace('name = "psc-endpoint"', 'name = "psc${random_id.suffix.hex}"').replace(
        'target = "all-apis"', 'target = "all-apis"\n load_balancing_scheme = ""')
    assert not _fails(tmp_path, good) & {"PSC-SCHEME", "PSC-NAME", "PSC-ADDRESS"}


def test_firewall_policy_rules_are_created_one_after_another(tmp_path):
    rule = 'resource "google_compute_network_firewall_policy_rule" "%s" {\n firewall_policy = "p"\n priority = %d\n direction = "INGRESS"\n action = "allow"\n match {\n  src_ip_ranges = ["10.0.0.0/8"]\n }\n%s}\n'
    bad = rule % ("a", 1, "") + rule % ("b", 2, "")
    assert "FWPOLICY-ORDER" in _fails(tmp_path, bad)
    good = rule % ("a", 1, "") + rule % ("b", 2, " depends_on = [google_compute_network_firewall_policy_rule.a]\n")
    assert "FWPOLICY-ORDER" not in _fails(tmp_path, good)


def test_firewall_policy_allow_from_anywhere_is_refused(tmp_path):
    bad = ('resource "google_compute_network_firewall_policy_rule" "a" {\n firewall_policy = "p"\n priority = 1\n direction = "INGRESS"\n'
           ' action = "allow"\n match {\n  src_ip_ranges = ["0.0.0.0/0"]\n }\n}\n')
    assert "OPEN-CIDR" in _fails(tmp_path, bad)


def test_instance_schedule_needs_the_compute_service_agent_grant(tmp_path):
    vm = ('resource "google_compute_resource_policy" "s" {\n name = "s"\n instance_schedule_policy {\n  time_zone = "UTC"\n }\n}\n'
          'resource "google_compute_instance" "vm" {\n name = "v"\n resource_policies = [google_compute_resource_policy.s.id]\n}\n')
    assert "SCHEDULE-AGENT-GRANT" in _fails(tmp_path, vm)
    grant = ('resource "google_project_iam_member" "agent" {\n project = "p"\n role = "roles/compute.instanceAdmin.v1"\n'
             ' member = "serviceAccount:service-1@compute-system.iam.gserviceaccount.com"\n}\n')
    assert "SCHEDULE-AGENT-GRANT" in _fails(tmp_path, vm + grant)  # the VM must also wait for the grant
    waits = vm.replace('resource_policies = [google_compute_resource_policy.s.id]\n',
                       'resource_policies = [google_compute_resource_policy.s.id]\n depends_on = [google_project_iam_member.agent]\n')
    assert "SCHEDULE-AGENT-GRANT" not in _fails(tmp_path, waits + grant)


def test_snapshots_must_not_outlive_the_disk(tmp_path):
    bad = ('resource "google_compute_resource_policy" "s" {\n name = "s"\n snapshot_schedule_policy {\n  schedule {\n   daily_schedule {\n    days_in_cycle = 1\n    start_time = "20:00"\n   }\n  }\n'
           '  retention_policy {\n   max_retention_days = 7\n  }\n }\n}\n')
    assert "SNAPSHOT-KEEP" in _fails(tmp_path, bad)


def test_pubsub_topic_must_reference_its_schema(tmp_path):
    bad = 'resource "google_pubsub_topic" "t" {\n name = "t"\n schema_settings {\n  schema = "projects/p/schemas/s"\n  encoding = "JSON"\n }\n}\n'
    assert "PUBSUB-SCHEMA-REF" in _fails(tmp_path, bad)


def test_log_sink_must_reference_its_bucket(tmp_path):
    bad = 'resource "google_logging_project_sink" "s" {\n name = "s"\n destination = "logging.googleapis.com/projects/p/locations/l/buckets/b"\n}\n'
    assert "SINK-BUCKET-REF" in _fails(tmp_path, bad)


def test_dns_peering_zone_needs_its_consumer_network(tmp_path):
    bad = ('resource "google_dns_managed_zone" "z" {\n name = "z"\n dns_name = "a.b."\n visibility = "private"\n'
           ' peering_config {\n  target_network {\n   network_url = "n"\n  }\n }\n}\n')
    assert "DNS-PEERING-NETWORK" in _fails(tmp_path, bad)


@pytest.mark.parametrize("rtype", ["google_iam_workload_identity_pool", "google_pubsub_schema", "google_monitoring_custom_service",
                                   "google_healthcare_dataset", "google_clouddeploy_target", "google_compute_network_firewall_policy"])
def test_new_resources_must_wait_for_their_api(tmp_path, rtype):
    assert "API-ORDER" in _fails(tmp_path, f'resource "{rtype}" "x" {{\n name = "x"\n}}\n')


def test_names_that_google_limits_are_checked(tmp_path):
    bad = ('resource "google_iam_workload_identity_pool" "p" {\n workload_identity_pool_id = "ab"\n}\n')
    assert "NAME-LENGTH" in _fails(tmp_path, bad)


def test_unique_names_apply_to_the_new_types(tmp_path):
    assert "UNIQUE-NAME" in _fails(tmp_path, 'resource "google_compute_disk" "d" {\n name = "data"\n}\n')
    assert "UNIQUE-NAME" in _fails(tmp_path, 'resource "google_logging_project_bucket_config" "b" {\n bucket_id = "audit"\n}\n')


# ---- cost, prompts, diagram -----------------------------------------------------------------------------------------

def test_a_psc_endpoint_has_no_hourly_cost_but_a_load_balancer_rule_does(tmp_path, monkeypatch):
    from agents.finops import tools
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    for name, target in (("psc", "all-apis"), ("lb", "google_compute_target_http_proxy.p.id")):
        d = tmp_path / name
        d.mkdir()
        (d / "main.tf").write_text(f'resource "google_compute_global_forwarding_rule" "f" {{\n name = "f"\n target = "{target}"\n}}\n')
    assert tools._estimate("psc", live_pricing=False)["total_high"] == 0
    assert tools._estimate("lb", live_pricing=False)["total_high"] > 0


def test_every_new_recipe_exists_and_keeps_its_hard_rules():
    from agents.terraform_generator.prompts import GENERATOR_INSTRUCTION as g
    for key in ("Workload Identity Federation (WIF)", "Persistent disk with a snapshot schedule", "BigQuery analytics",
                "Pub/Sub schema with a dead-letter topic", "SLO monitoring", "Private Service Connect (PSC)", "Gemini app on Cloud Run",
                "Cloud Healthcare FHIR", "Network firewall policy", "DNS peering hub", "Cloud Deploy pipeline",
                "Spot VM with a start and stop schedule", "Central audit logging"):
        assert key in g, key
    for rule in ("attribute_condition", 'load_balancing_scheme = ""', "APPLY_RETENTION_POLICY", "compute-system.iam.gserviceaccount.com",
                 "select_slo_burn_rate", "depends_on the first", "peering_config", "require_approval", "roles/aiplatform.user"):
        assert rule in g, rule
    assert "sts, healthcare, clouddeploy" in g


def test_architect_lists_the_new_services_as_deployable():
    from agents.architect.prompts import ARCHITECT_INSTRUCTION as a
    for word in ("Workload Identity Federation", "snapshot schedules", "Private Service Connect", "Healthcare", "Cloud Deploy",
                 "SLOs", "audit log", "Gemini", "firewall policies", "peering zones"):
        assert word in a, word
    assert "sts, healthcare, clouddeploy" in a


def test_the_diagram_draws_the_new_types_with_a_layer_and_a_name():
    from agents.common import diagram
    for t in NEW_TYPES - {"google_compute_disk_resource_policy_attachment", "google_bigquery_dataset_access",
                          "google_compute_network_firewall_policy_association", "google_compute_network_firewall_policy_rule",
                          "google_iam_workload_identity_pool_provider", "google_healthcare_fhir_store_iam_member"}:
        assert diagram._TYPE_LAYER.get(t), t
        assert t in diagram._FRIENDLY, t
    graph = diagram.build_graph(FIX / "slo")
    assert {n["type"] for n in graph["nodes"]} >= {"google_monitoring_slo", "google_monitoring_custom_service"}
