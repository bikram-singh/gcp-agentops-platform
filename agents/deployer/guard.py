"""Plan guard: decides whether a Terraform plan is allowed to be deployed to the sandbox.

Pure functions (no I/O) so they are easy to test. The plan comes from `terraform show -json`.
"""
from __future__ import annotations

import os
import re

ALLOWED_TYPES = {
    # APIs and helpers
    "google_project_service", "random_password", "random_id",
    # Networking
    "google_compute_network", "google_compute_subnetwork", "google_compute_global_address",
    "google_compute_address", "google_compute_router", "google_compute_router_nat",
    "google_service_networking_connection", "google_vpc_access_connector", "google_compute_firewall",
    "google_dns_managed_zone", "google_dns_record_set",
    # Compute and containers
    "google_compute_instance", "google_container_cluster", "google_container_node_pool",
    "google_cloud_run_v2_service", "google_cloud_run_v2_service_iam_member", "google_cloud_run_v2_job",
    "google_cloud_run_v2_job_iam_member",
    "google_cloud_scheduler_job",
    # Data and messaging
    "google_sql_database_instance", "google_sql_database", "google_sql_user",
    "google_storage_bucket", "google_storage_bucket_iam_member",
    "google_pubsub_topic", "google_pubsub_subscription",
    "google_pubsub_topic_iam_member", "google_pubsub_subscription_iam_member",
    "google_bigquery_dataset", "google_bigquery_table", "google_bigquery_dataset_iam_member",
    "google_artifact_registry_repository", "google_artifact_registry_repository_iam_member",
    # Security and identity
    "google_secret_manager_secret", "google_secret_manager_secret_version",
    "google_secret_manager_secret_iam_member",
    "google_kms_key_ring", "google_kms_crypto_key", "google_kms_crypto_key_iam_member",
    "google_service_account", "google_service_account_iam_member", "google_project_iam_member",
    # Orchestration and events
    "google_workflows_workflow", "google_cloud_tasks_queue", "google_eventarc_trigger",
    # Observability
    "google_logging_project_sink", "google_logging_metric",
    "google_monitoring_notification_channel", "google_monitoring_alert_policy",
    # Database and edge security
    "google_firestore_database", "google_compute_security_policy",
    "google_redis_instance",
    # Load balancer in front of Cloud Run (serverless NEG), with Cloud Armor and certificates
    "google_compute_region_network_endpoint_group", "google_compute_backend_service", "google_compute_url_map",
    "google_compute_target_http_proxy", "google_compute_target_https_proxy", "google_compute_global_forwarding_rule",
    "google_compute_managed_ssl_certificate", "google_compute_health_check", "google_compute_security_policy_rule",
    "google_compute_ssl_policy", "google_compute_route", "google_cloud_run_service_iam_member",
    "google_certificate_manager_dns_authorization", "google_certificate_manager_certificate",
    "google_certificate_manager_certificate_map", "google_certificate_manager_certificate_map_entry",
    # Spanner, Cloud Functions (2nd gen), Filestore
    "google_spanner_instance", "google_spanner_database", "google_spanner_database_iam_member",
    "google_spanner_instance_iam_member", "google_project_service_identity",
    "google_cloudfunctions2_function", "google_cloudfunctions2_function_iam_member", "google_storage_bucket_object",
    "google_filestore_instance",
    # HA VPN between two VPCs
    "google_compute_ha_vpn_gateway", "google_compute_vpn_tunnel", "google_compute_router_interface",
    "google_compute_router_peer",
    # Monitoring pack, MIG + internal load balancer, VPC peering, Network Connectivity Center
    "google_monitoring_uptime_check_config", "google_monitoring_dashboard",
    "google_compute_instance_template", "google_compute_region_instance_group_manager",
    "google_compute_region_health_check", "google_compute_region_backend_service", "google_compute_forwarding_rule",
    "google_compute_network_peering", "google_compute_subnetwork_iam_member",
    "google_network_connectivity_hub", "google_network_connectivity_spoke",
    # Workload Identity Federation, disk snapshots and instance schedules, BigQuery views and routines, Pub/Sub schemas,
    # SLOs, Healthcare FHIR, network firewall policies, Cloud Deploy, central audit logging
    "google_iam_workload_identity_pool", "google_iam_workload_identity_pool_provider",
    "google_compute_disk", "google_compute_resource_policy", "google_compute_disk_resource_policy_attachment",
    "google_bigquery_dataset_access", "google_bigquery_routine", "google_pubsub_schema",
    "google_monitoring_custom_service", "google_monitoring_slo",
    "google_healthcare_dataset", "google_healthcare_fhir_store", "google_healthcare_fhir_store_iam_member",
    "google_compute_network_firewall_policy", "google_compute_network_firewall_policy_rule",
    "google_compute_network_firewall_policy_association",
    "google_clouddeploy_target", "google_clouddeploy_delivery_pipeline",
    "google_logging_project_bucket_config", "google_project_iam_audit_config",
    # Data engineering: Dataproc, Dataflow, Dataplex, Analytics Hub, Bigtable, Data Fusion, Composer
    "google_dataproc_cluster", "google_dataflow_job",
    "google_dataplex_lake", "google_dataplex_zone", "google_dataplex_asset",
    "google_bigquery_analytics_hub_data_exchange", "google_bigquery_analytics_hub_listing",
    "google_bigtable_instance", "google_bigtable_table",
    "google_data_fusion_instance", "google_composer_environment",
}
# Types whose provider default (or a careless setting) blocks `terraform destroy`; the sandbox must stay destroyable.
DELETION_PROTECTED_TYPES = {
    "google_container_cluster", "google_bigquery_table", "google_cloud_run_v2_service",
    "google_cloud_run_v2_job", "google_compute_instance", "google_redis_instance", "google_spanner_database",
    "google_filestore_instance", "google_workflows_workflow", "google_bigtable_instance",
}
PRIMITIVE_ROLES = {"roles/owner", "roles/editor"}
# Google APIs that google_project_service may enable. A wrong name (for example kms.googleapis.com instead of
# cloudkms.googleapis.com) only fails at apply time with a misleading "permission denied", so it is refused at plan time.
ALLOWED_APIS = {
    "compute.googleapis.com", "container.googleapis.com", "run.googleapis.com", "cloudscheduler.googleapis.com",
    "sqladmin.googleapis.com", "servicenetworking.googleapis.com", "vpcaccess.googleapis.com",
    "storage.googleapis.com", "storage-component.googleapis.com", "pubsub.googleapis.com",
    "bigquery.googleapis.com", "artifactregistry.googleapis.com", "secretmanager.googleapis.com",
    "cloudkms.googleapis.com", "iam.googleapis.com", "iamcredentials.googleapis.com",
    "dns.googleapis.com", "logging.googleapis.com", "monitoring.googleapis.com",
    "cloudresourcemanager.googleapis.com", "serviceusage.googleapis.com", "cloudbuild.googleapis.com",
    "aiplatform.googleapis.com", "eventarc.googleapis.com", "workflows.googleapis.com",
    "cloudfunctions.googleapis.com", "redis.googleapis.com", "firestore.googleapis.com",
    "cloudtasks.googleapis.com", "certificatemanager.googleapis.com", "spanner.googleapis.com", "file.googleapis.com",
    "networkservices.googleapis.com", "networksecurity.googleapis.com", "networkconnectivity.googleapis.com",
    "sts.googleapis.com", "healthcare.googleapis.com", "clouddeploy.googleapis.com",
    "dataproc.googleapis.com", "dataflow.googleapis.com", "dataplex.googleapis.com", "analyticshub.googleapis.com",
    "bigtableadmin.googleapis.com", "bigtable.googleapis.com", "datafusion.googleapis.com", "composer.googleapis.com",
}
# Read-only lookups (Terraform `data` blocks). They create nothing, so they are allowed and not counted as resources.
# Typical use: the email of the Cloud Storage or Pub/Sub service agent, to grant it a role on a topic or key.
ALLOWED_DATA_TYPES = {
    "google_storage_project_service_account", "google_project", "google_client_config",
    "google_compute_default_service_account", "google_iam_policy", "archive_file",
}


DEFAULT_REGIONS = "asia-south1,asia-south2"
_ZONE = re.compile(r"^([a-z]+-[a-z]+\d+)-[a-z]$")


def allowed_regions() -> tuple[str, ...]:
    """Regions a sandbox deploy may use (AGENTOPS_ALLOWED_REGIONS, comma separated). Empty setting means any region."""
    raw = os.getenv("AGENTOPS_ALLOWED_REGIONS", DEFAULT_REGIONS)
    return tuple(x.strip().lower() for x in raw.split(",") if x.strip())


def _region_problem(after: dict, allowed: tuple[str, ...]) -> str | None:
    """The first location in a planned resource that is outside the allowed regions, or None."""
    cfg = after.get("config")
    if isinstance(cfg, str) and cfg.lower().startswith("regional-") and cfg.lower()[9:] not in allowed:  # Spanner
        return f"config '{cfg}' is outside the allowed regions ({', '.join(allowed)})"
    for key in ("region", "location", "zone"):
        v = after.get(key)
        if not isinstance(v, str) or not v:
            continue  # unknown until apply, or not set
        low = v.lower()
        if low in {"global", "regional"} or "/" in low:
            continue
        zone = _ZONE.match(low)
        region = zone.group(1) if zone else low
        if region not in allowed:
            return f"{key} '{v}' is outside the allowed regions ({', '.join(allowed)})"
    return None


def _config_refs(plan: dict, address: str, attribute: str) -> list[str]:
    """References used by a resource attribute in the configuration (for values unknown until apply)."""
    address = re.sub(r"\[[^\]]*\]$", "", address)  # the configuration has no for_each key or count index
    stack = [plan.get("configuration", {}).get("root_module", {})]
    while stack:
        mod = stack.pop()
        for res in mod.get("resources", []):
            if res.get("address") == address:
                return res.get("expressions", {}).get(attribute, {}).get("references", []) or []
        stack.extend(c.get("module", {}) for c in mod.get("module_calls", {}).values())
    return []


# The Shared VPC chip may put these (and only these) in the optional service project; everything else must stay in the sandbox.
SERVICE_PROJECT_TYPES = {"google_compute_instance", "google_service_account", "google_project_service", "google_project_iam_member",
                         "google_compute_disk"}


def evaluate_plan(plan: dict, cost_high: float, max_monthly_usd: float, project: str | None = None,
                  adopted: frozenset | set = frozenset(), regions: tuple[str, ...] | None = None,
                  service_project: str | None = None) -> list[str]:
    """Return a list of violations (empty list means the plan may be deployed after human approval).

    `adopted` holds addresses of existing resources that were imported into the state; for those an in-place update is allowed.
    """
    violations: list[str] = []
    allowed = allowed_regions() if regions is None else regions
    for rc in plan.get("resource_changes", []):
        change = rc.get("change", {})
        actions = change.get("actions", [])
        if actions == ["no-op"]:
            continue
        addr, rtype = rc.get("address", "?"), rc.get("type", "?")
        if rc.get("mode") == "data":
            if rtype not in ALLOWED_DATA_TYPES:
                violations.append(f"{addr}: data source '{rtype}' is not on the allowed lookups list")
            elif actions != ["read"]:
                violations.append(f"{addr}: a data source may only be read, plan says {actions}")
            continue
        after = change.get("after") or {}
        if rtype not in ALLOWED_TYPES:
            violations.append(f"{addr}: resource type '{rtype}' is not on the deploy allowlist")
        if project and service_project and after.get("project") == service_project:
            if rtype not in SERVICE_PROJECT_TYPES:
                violations.append(f"{addr}: only VMs, disks, service accounts, IAM roles and APIs may be created in the service project '{service_project}'")
        elif project and after.get("project") not in (None, project):
            violations.append(f"{addr}: would be created in project '{after.get('project')}', not the sandbox '{project}'")
        if project and rtype not in {"random_password", "random_id"} and "project" in after and after.get("project") is None:
            violations.append(f"{addr}: project is not set in the plan, refusing (could land in the wrong project)")
        if allowed:
            problem = _region_problem(after, allowed)
            if problem:
                violations.append(f"{addr}: {problem}")
        if rtype == "google_project_service":
            api = after.get("service")
            if api not in ALLOWED_APIS:
                violations.append(f"{addr}: API '{api}' is not a known Google API name (check the spelling, "
                                  f"for example Cloud KMS is cloudkms.googleapis.com)")
        if actions != ["create"] and not (addr in adopted and actions == ["update"]):
            violations.append(f"{addr}: only 'create' is allowed for a sandbox deploy, plan says {actions}")
        if rtype in ("google_project_iam_member", "google_compute_subnetwork_iam_member"):
            role, member = str(after.get("role", "")), after.get("member")
            if role in PRIMITIVE_ROLES:
                violations.append(f"{addr}: primitive role {role} is not allowed")
            if member is None:
                refs = _config_refs(plan, addr, "member")
                if not any(r.startswith("google_service_account.") for r in refs):
                    violations.append(f"{addr}: member must be a service account created in this plan")
            elif not str(member).startswith("serviceAccount:"):
                violations.append(f"{addr}: member must be a service account, got '{member}'")
        if rtype in DELETION_PROTECTED_TYPES and (after.get("deletion_protection") is True
                                                  or after.get("deletion_protection_enabled") is True):
            violations.append(f"{addr}: set deletion_protection = false so the sandbox can be destroyed")
        if rtype == "google_firestore_database" and after.get("deletion_policy") != "DELETE":
            violations.append(f"{addr}: set deletion_policy = \"DELETE\" so the sandbox can remove the database "
                              "(the default leaves it behind)")
        if rtype == "google_sql_database_instance" and after.get("deletion_protection") is not False:
            violations.append(f"{addr}: set deletion_protection = false so the sandbox can be destroyed")
    if cost_high > max_monthly_usd:
        violations.append(f"estimated monthly cost up to USD {cost_high:g} exceeds the cap of USD {max_monthly_usd:g}")
    return violations


def summarize_plan(plan: dict) -> dict:
    counts: dict[str, int] = {}
    changes = []
    for rc in plan.get("resource_changes", []):
        actions = rc.get("change", {}).get("actions", [])
        if actions == ["no-op"] or rc.get("mode") == "data":
            continue
        counts[rc.get("type", "?")] = counts.get(rc.get("type", "?"), 0) + 1
        after = rc.get("change", {}).get("after") or {}
        name = after.get("name") or after.get("account_id") or after.get("service") or after.get("role")
        changes.append({"address": rc.get("address"), "type": rc.get("type"), "actions": actions,
                        "name": name if isinstance(name, str) else None})
    return {"total": len(changes), "by_type": counts, "changes": changes}
