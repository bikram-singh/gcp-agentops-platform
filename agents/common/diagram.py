"""Architecture graph of a generated Terraform directory: what is in the design and how the pieces depend on each other.

Pure function of the .tf files (no GCP calls), so it works at any stage, before anything is deployed. The UI draws it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from agents.security_reviewer.rules import load_resources

# Types that are plumbing, not architecture. They are counted instead of drawn.
_HIDDEN = {"random_id", "random_password", "google_project_service", "google_secret_manager_secret_version",
           "google_sql_database", "google_sql_user", "google_dns_record_set", "google_compute_router_interface",
           "google_compute_router_peer", "google_compute_disk_resource_policy_attachment", "google_bigquery_dataset_access",
           "google_compute_network_firewall_policy_association", "google_compute_network_firewall_policy_rule",
           "google_iam_workload_identity_pool_provider", "google_healthcare_fhir_store_iam_member", "google_certificate_manager_certificate_map_entry", "google_storage_bucket_object"}
_IAM_SUFFIX = "_iam_member"

LAYERS = [
    ("edge", "Edge and security"),
    ("compute", "Compute and containers"),
    ("flow", "Messaging and orchestration"),
    ("data", "Data and storage"),
    ("network", "Networking"),
    ("identity", "Identity and secrets"),
    ("ops", "Operations"),
    ("other", "Other"),
]
_LAYER = {
    "edge": ("google_compute_security_policy", "google_dns_managed_zone", "google_compute_global_forwarding_rule",
             "google_compute_forwarding_rule", "google_compute_url_map", "google_compute_target_https_proxy",
             "google_compute_backend_service", "google_compute_managed_ssl_certificate", "google_certificate_manager_certificate",
             "google_compute_region_network_endpoint_group", "google_compute_health_check", "google_compute_target_http_proxy",
             "google_compute_region_backend_service", "google_compute_region_health_check",
             "google_certificate_manager_certificate_map", "google_certificate_manager_dns_authorization"),
    "compute": ("google_compute_instance", "google_compute_instance_template", "google_compute_instance_group_manager",
                "google_compute_region_instance_group_manager", "google_compute_autoscaler", "google_container_cluster",
                "google_container_node_pool", "google_cloud_run_v2_service", "google_cloud_run_v2_job",
                "google_cloudfunctions2_function", "google_cloud_scheduler_job", "google_compute_resource_policy",
                "google_dataproc_cluster", "google_dataflow_job", "google_data_fusion_instance", "google_composer_environment"),
    "flow": ("google_pubsub_topic", "google_pubsub_subscription", "google_workflows_workflow", "google_cloud_tasks_queue",
             "google_eventarc_trigger", "google_pubsub_schema", "google_clouddeploy_target", "google_clouddeploy_delivery_pipeline"),
    "data": ("google_sql_database_instance", "google_storage_bucket", "google_bigquery_dataset", "google_bigquery_table",
             "google_firestore_database", "google_redis_instance", "google_spanner_instance", "google_spanner_database",
             "google_filestore_instance", "google_artifact_registry_repository", "google_compute_disk",
             "google_bigquery_routine", "google_healthcare_dataset", "google_healthcare_fhir_store",
             "google_dataplex_lake", "google_dataplex_zone", "google_dataplex_asset", "google_bigquery_analytics_hub_data_exchange",
             "google_bigquery_analytics_hub_listing", "google_bigtable_instance", "google_bigtable_table"),
    "network": ("google_compute_network", "google_compute_subnetwork", "google_compute_router", "google_compute_router_nat", "google_compute_firewall",
                "google_compute_address", "google_compute_global_address", "google_vpc_access_connector", "google_service_networking_connection",
                "google_compute_ha_vpn_gateway", "google_compute_external_vpn_gateway", "google_compute_vpn_tunnel",
                "google_compute_network_peering", "google_compute_subnetwork_iam_member", "google_network_connectivity_hub", "google_network_connectivity_spoke", "google_compute_network_firewall_policy"),
    "identity": ("google_service_account", "google_secret_manager_secret", "google_kms_key_ring", "google_kms_crypto_key",
                 "google_iam_workload_identity_pool"),
    "ops": ("google_logging_project_sink", "google_logging_metric", "google_monitoring_notification_channel",
            "google_monitoring_alert_policy", "google_monitoring_uptime_check_config", "google_monitoring_dashboard",
            "google_monitoring_custom_service", "google_monitoring_slo", "google_logging_project_bucket_config",
            "google_project_iam_audit_config"),
}
# Resource type -> icon file in ui/assets/icons (Google Cloud icon set). A type with no entry is drawn without an icon.
ICONS = {
    "google_compute_instance": "Compute-Engine", "google_compute_instance_template": "Compute-Engine",
    "google_compute_instance_group_manager": "Compute-Engine", "google_compute_region_instance_group_manager": "Compute-Engine",
    "google_compute_autoscaler": "Compute-Engine", "google_compute_network": "Virtual-Private-Cloud",
    "google_compute_subnetwork": "Virtual-Private-Cloud", "google_compute_subnetwork_iam_member": "Virtual-Private-Cloud", "google_compute_router": "Cloud-Router",
    "google_compute_router_nat": "Cloud-NAT", "google_compute_firewall": "Cloud-Firewall-Rules",
    "google_container_cluster": "Google-Kubernetes-Engine", "google_container_node_pool": "Google-Kubernetes-Engine",
    "google_cloud_run_v2_service": "Cloud-Run", "google_cloud_run_v2_job": "Cloud-Run",
    "google_cloud_scheduler_job": "Cloud-Scheduler", "google_sql_database_instance": "Cloud-SQL",
    "google_storage_bucket": "Cloud-Storage", "google_pubsub_topic": "PubSub", "google_pubsub_subscription": "PubSub",
    "google_bigquery_dataset": "BigQuery", "google_bigquery_table": "BigQuery", "google_firestore_database": "Firestore",
    "google_artifact_registry_repository": "Artifact-Registry", "google_secret_manager_secret": "Secret-Manager",
    "google_kms_key_ring": "Key-Management-Service", "google_kms_crypto_key": "Key-Management-Service",
    "google_service_account": "Identity-And-Access-Management", "google_workflows_workflow": "Workflows",
    "google_cloud_tasks_queue": "Cloud-Tasks", "google_eventarc_trigger": "Eventarc", "google_dns_managed_zone": "Cloud-DNS",
    "google_compute_security_policy": "Cloud-Armor", "google_logging_project_sink": "Cloud-Logging",
    "google_logging_metric": "Cloud-Logging", "google_monitoring_alert_policy": "Cloud-Monitoring",
    "google_monitoring_notification_channel": "Cloud-Monitoring", "google_vpc_access_connector": "Connectors",
    "google_compute_global_address": "Cloud-External-IP-Addresses", "google_compute_address": "Cloud-External-IP-Addresses",
    "google_service_networking_connection": "Private-Service-Connect", "google_redis_instance": "Memorystore",
    "google_spanner_instance": "Cloud-Spanner", "google_spanner_database": "Cloud-Spanner",
    "google_cloudfunctions2_function": "Cloud-Functions", "google_compute_global_forwarding_rule": "Cloud-Load-Balancing",
    "google_compute_forwarding_rule": "Cloud-Load-Balancing", "google_compute_url_map": "Cloud-Load-Balancing",
    "google_compute_target_https_proxy": "Cloud-Load-Balancing", "google_compute_backend_service": "Cloud-Load-Balancing",
    "google_compute_health_check": "Cloud-Load-Balancing", "google_compute_region_network_endpoint_group": "Cloud-Load-Balancing",
    "google_compute_ha_vpn_gateway": "Cloud-VPN", "google_compute_vpn_tunnel": "Cloud-VPN",
    "google_compute_external_vpn_gateway": "Cloud-VPN", "google_filestore_instance": "Filestore",
    "google_compute_managed_ssl_certificate": "Certificate-Manager", "google_compute_target_http_proxy": "Cloud-Load-Balancing",
    "google_compute_region_network_endpoint_group": "Cloud-Load-Balancing", "google_certificate_manager_certificate_map": "Certificate-Manager",
    "google_certificate_manager_dns_authorization": "Certificate-Manager", "google_certificate_manager_certificate": "Certificate-Manager",
    "google_compute_region_instance_group_manager": "Compute-Engine", "google_compute_region_backend_service": "Cloud-Load-Balancing",
    "google_compute_region_health_check": "Cloud-Load-Balancing", "google_monitoring_uptime_check_config": "Cloud-Monitoring",
    "google_monitoring_dashboard": "Cloud-Monitoring", "google_compute_network_peering": "Virtual-Private-Cloud",
    "google_network_connectivity_hub": "Virtual-Private-Cloud", "google_network_connectivity_spoke": "Virtual-Private-Cloud",
    "google_iam_workload_identity_pool": "Identity-And-Access-Management", "google_compute_disk": "Persistent-Disk",
    "google_compute_resource_policy": "Compute-Engine", "google_bigquery_routine": "BigQuery", "google_pubsub_schema": "PubSub",
    "google_monitoring_custom_service": "Cloud-Monitoring", "google_monitoring_slo": "Cloud-Monitoring",
    "google_healthcare_dataset": "Cloud-Generic", "google_healthcare_fhir_store": "Cloud-Generic",
    "google_compute_network_firewall_policy": "Cloud-Firewall-Rules", "google_clouddeploy_target": "Cloud-Generic",
    "google_clouddeploy_delivery_pipeline": "Cloud-Generic", "google_logging_project_bucket_config": "Cloud-Logging",
    "google_project_iam_audit_config": "Cloud-Logging",
    "google_dataproc_cluster": "Cloud-Generic", "google_dataflow_job": "Cloud-Generic", "google_dataplex_lake": "Cloud-Generic",
    "google_dataplex_zone": "Cloud-Generic", "google_dataplex_asset": "Cloud-Generic", "google_bigquery_analytics_hub_data_exchange": "BigQuery",
    "google_bigquery_analytics_hub_listing": "BigQuery", "google_bigtable_instance": "Bigtable", "google_bigtable_table": "Bigtable",
    "google_data_fusion_instance": "Cloud-Generic", "google_composer_environment": "Cloud-Generic",
}
_TYPE_LAYER = {t: k for k, ts in _LAYER.items() for t in ts}
_REF = re.compile(r"\b(google_[a-z0-9_]+)\.([A-Za-z0-9_]+)")


_FRIENDLY = {
    "google_compute_instance": "VM instance", "google_compute_network": "VPC network", "google_compute_subnetwork": "Subnet", "google_compute_subnetwork_iam_member": "Subnet access grant",
    "google_compute_router": "Cloud Router", "google_compute_router_nat": "Cloud NAT", "google_compute_firewall": "Firewall rule",
    "google_container_cluster": "GKE cluster", "google_container_node_pool": "GKE node pool",
    "google_cloud_run_v2_service": "Cloud Run service", "google_cloud_run_v2_job": "Cloud Run job",
    "google_cloud_scheduler_job": "Scheduler job", "google_sql_database_instance": "Cloud SQL", "google_storage_bucket": "Storage bucket",
    "google_pubsub_topic": "Pub/Sub topic", "google_pubsub_subscription": "Pub/Sub subscription",
    "google_bigquery_dataset": "BigQuery dataset", "google_bigquery_table": "BigQuery table", "google_firestore_database": "Firestore",
    "google_artifact_registry_repository": "Artifact Registry", "google_secret_manager_secret": "Secret",
    "google_kms_key_ring": "KMS key ring", "google_kms_crypto_key": "KMS key", "google_service_account": "Service account",
    "google_workflows_workflow": "Workflow", "google_cloud_tasks_queue": "Tasks queue", "google_eventarc_trigger": "Eventarc trigger",
    "google_dns_managed_zone": "Cloud DNS zone", "google_compute_security_policy": "Cloud Armor policy",
    "google_logging_project_sink": "Log sink", "google_logging_metric": "Log metric",
    "google_monitoring_alert_policy": "Alert policy", "google_monitoring_notification_channel": "Notification channel",
    "google_vpc_access_connector": "VPC connector", "google_compute_global_address": "Reserved address",
    "google_compute_address": "IP address", "google_service_networking_connection": "Private service access",
    "google_redis_instance": "Memorystore Redis", "google_spanner_instance": "Spanner instance", "google_spanner_database": "Spanner database",
    "google_cloudfunctions2_function": "Cloud Function", "google_compute_global_forwarding_rule": "Load balancer",
    "google_compute_url_map": "URL map", "google_compute_backend_service": "Backend service",
    "google_compute_target_https_proxy": "HTTPS proxy", "google_compute_instance_template": "Instance template",
    "google_compute_instance_group_manager": "Managed instance group", "google_compute_autoscaler": "Autoscaler",
    "google_compute_ha_vpn_gateway": "HA VPN gateway", "google_compute_vpn_tunnel": "VPN tunnel",
    "google_filestore_instance": "Filestore", "google_compute_health_check": "Health check",
    "google_compute_region_instance_group_manager": "Managed instance group", "google_compute_region_backend_service": "Backend service",
    "google_compute_region_health_check": "Health check", "google_compute_forwarding_rule": "Internal load balancer",
    "google_monitoring_uptime_check_config": "Uptime check", "google_monitoring_dashboard": "Dashboard",
    "google_compute_network_peering": "VPC peering", "google_network_connectivity_hub": "NCC hub",
    "google_network_connectivity_spoke": "NCC spoke",
    "google_iam_workload_identity_pool": "Workload identity pool", "google_compute_disk": "Persistent disk",
    "google_compute_resource_policy": "Resource policy", "google_bigquery_routine": "BigQuery routine",
    "google_pubsub_schema": "Pub/Sub schema", "google_monitoring_custom_service": "Monitoring service",
    "google_monitoring_slo": "SLO", "google_healthcare_dataset": "Healthcare dataset", "google_healthcare_fhir_store": "FHIR store",
    "google_compute_network_firewall_policy": "Firewall policy", "google_clouddeploy_target": "Deploy target",
    "google_clouddeploy_delivery_pipeline": "Delivery pipeline", "google_logging_project_bucket_config": "Log bucket",
    "google_project_iam_audit_config": "Audit log config",
    "google_dataproc_cluster": "Dataproc cluster", "google_dataflow_job": "Dataflow job", "google_dataplex_lake": "Dataplex lake",
    "google_dataplex_zone": "Dataplex zone", "google_dataplex_asset": "Dataplex asset",
    "google_bigquery_analytics_hub_data_exchange": "Analytics Hub exchange", "google_bigquery_analytics_hub_listing": "Analytics Hub listing",
    "google_bigtable_instance": "Bigtable", "google_bigtable_table": "Bigtable table", "google_data_fusion_instance": "Data Fusion",
    "google_composer_environment": "Composer",
}


def _kind(rtype: str) -> str:
    return _FRIENDLY.get(rtype) or rtype.removeprefix("google_").replace("_", " ").capitalize()


def _scalars(body: dict, limit: int = 10) -> dict:
    """Plain top-level settings worth showing when a box is clicked (no references, no secrets, no labels)."""
    out = {}
    for k, v in body.items():
        if k.startswith("__") or k in ("labels", "metadata", "lifecycle") or len(out) >= limit:
            continue
        if isinstance(v, list) and len(v) == 1 and not isinstance(v[0], (dict, list)):
            v = v[0]
        if isinstance(v, str) and len(v) >= 2 and v[0] == '"' and v[-1] == '"':
            v = v[1:-1]
        if isinstance(v, bool) or isinstance(v, (int, float)) or (isinstance(v, str) and v and len(v) <= 60 and "${" not in v):
            out[k] = v
    return out


def _places(resources) -> list[str]:
    seen: list[str] = []
    for r in resources:
        for key in ("region", "location", "zone"):
            v = r.body.get(key)
            if isinstance(v, list) and len(v) == 1:
                v = v[0]
            if isinstance(v, str):
                v = v.strip('"')
                if key == "zone" and v.count("-") >= 2:
                    v = v.rsplit("-", 1)[0]
                if v and "${" not in v and v not in seen and re.fullmatch(r"[a-z]+-[a-z]+\d+|global|us|eu|asia", v):
                    seen.append(v)
    return seen


def build_graph(directory: Path, costs: dict | None = None, findings: list[dict] | None = None) -> dict:
    """costs: {address: (low_usd, high_usd)}; findings: reviewer findings as dicts. Both optional."""
    resources, errors = load_resources(Path(directory))
    costs = costs or {}
    flagged: dict[str, list[dict]] = {}
    for f in findings or []:
        flagged.setdefault(f.get("resource", ""), []).append({"rule": f.get("rule"), "severity": f.get("severity"),
                                                              "message": f.get("message")})
    nodes, hidden, iam = [], 0, 0
    index: dict[str, str] = {}
    for r in resources:
        if r.type.endswith(_IAM_SUFFIX) or r.type == "google_project_iam_member":
            iam += 1
            continue
        if r.type in _HIDDEN:
            hidden += 1
            continue
        nid = f"{r.type}.{r.name}"
        index[nid] = nid
        c = costs.get(nid)
        nodes.append({"id": nid, "type": r.type, "kind": _kind(r.type), "name": r.name,
                      "layer": _TYPE_LAYER.get(r.type, "other"), "icon": ICONS.get(r.type),
                      "attrs": _scalars(r.body), "cost": {"low": c[0], "high": c[1]} if c and c[1] else None,
                      "findings": flagged.get(nid, [])})
    edges, seen = [], set()
    for r in resources:
        src = f"{r.type}.{r.name}"
        if src not in index:
            continue
        for rt, rn in _REF.findall(json.dumps(r.body, default=str)):
            dst = f"{rt}.{rn}"
            if dst in index and dst != src and (src, dst) not in seen:
                seen.add((src, dst))
                edges.append({"from": src, "to": dst})
    used = {n["layer"] for n in nodes}
    return {"layers": [{"id": k, "label": v} for k, v in LAYERS if k in used], "nodes": nodes, "edges": edges,
            "regions": _places(resources), "hidden": {"apis_and_helpers": hidden, "iam_bindings": iam}, "parse_errors": errors}
