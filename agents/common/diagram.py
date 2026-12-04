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
           "google_sql_database", "google_sql_user", "google_dns_record_set"}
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
             "google_compute_region_network_endpoint_group", "google_compute_health_check", "google_compute_global_address"),
    "compute": ("google_compute_instance", "google_compute_instance_template", "google_compute_instance_group_manager",
                "google_compute_region_instance_group_manager", "google_compute_autoscaler", "google_container_cluster",
                "google_container_node_pool", "google_cloud_run_v2_service", "google_cloud_run_v2_job",
                "google_cloudfunctions2_function", "google_cloud_scheduler_job"),
    "flow": ("google_pubsub_topic", "google_pubsub_subscription", "google_workflows_workflow", "google_cloud_tasks_queue",
             "google_eventarc_trigger"),
    "data": ("google_sql_database_instance", "google_storage_bucket", "google_bigquery_dataset", "google_bigquery_table",
             "google_firestore_database", "google_redis_instance", "google_spanner_instance", "google_spanner_database",
             "google_filestore_instance", "google_artifact_registry_repository"),
    "network": ("google_compute_network", "google_compute_subnetwork", "google_compute_router", "google_compute_router_nat", "google_compute_firewall",
                "google_compute_address", "google_vpc_access_connector", "google_service_networking_connection",
                "google_compute_ha_vpn_gateway", "google_compute_external_vpn_gateway", "google_compute_vpn_tunnel"),
    "identity": ("google_service_account", "google_secret_manager_secret", "google_kms_key_ring", "google_kms_crypto_key"),
    "ops": ("google_logging_project_sink", "google_logging_metric", "google_monitoring_notification_channel",
            "google_monitoring_alert_policy"),
}
# Resource type -> icon file in ui/assets/icons (Google Cloud icon set). A type with no entry is drawn without an icon.
ICONS = {
    "google_compute_instance": "Compute-Engine", "google_compute_instance_template": "Compute-Engine",
    "google_compute_instance_group_manager": "Compute-Engine", "google_compute_region_instance_group_manager": "Compute-Engine",
    "google_compute_autoscaler": "Compute-Engine", "google_compute_network": "Virtual-Private-Cloud",
    "google_compute_subnetwork": "Virtual-Private-Cloud", "google_compute_router": "Cloud-Router",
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
    "google_compute_managed_ssl_certificate": "Certificate-Manager", "google_certificate_manager_certificate": "Certificate-Manager",
}
_TYPE_LAYER = {t: k for k, ts in _LAYER.items() for t in ts}
_REF = re.compile(r"\b(google_[a-z0-9_]+)\.([A-Za-z0-9_]+)")


_FRIENDLY = {
    "google_compute_instance": "VM instance", "google_compute_network": "VPC network", "google_compute_subnetwork": "Subnet",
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
}


def _kind(rtype: str) -> str:
    return _FRIENDLY.get(rtype) or rtype.removeprefix("google_").replace("_", " ").capitalize()


def build_graph(directory: Path) -> dict:
    resources, errors = load_resources(Path(directory))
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
        nodes.append({"id": nid, "type": r.type, "kind": _kind(r.type), "name": r.name,
                      "layer": _TYPE_LAYER.get(r.type, "other"), "icon": ICONS.get(r.type)})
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
            "hidden": {"apis_and_helpers": hidden, "iam_bindings": iam}, "parse_errors": errors}
