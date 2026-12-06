"""Deterministic security rules for generated Terraform (GCP only).

Rules run on parsed HCL, not on an LLM's opinion, so results are repeatable. Each finding has a
severity: FAIL (blocks, generator must fix) or WARN (reported, should be addressed).
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

import hcl2


@dataclass
class Finding:
    rule: str
    severity: str  # "FAIL" | "WARN"
    resource: str
    message: str
    fix: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Resource:
    type: str
    name: str
    body: dict
    file: str

    @property
    def addr(self) -> str:
        return f"{self.type}.{self.name}"


def _clean(v: Any) -> Any:
    """hcl2 may keep quotes on strings; normalise."""
    if isinstance(v, str) and len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        return v[1:-1]
    return v


def is_ref(v: Any) -> bool:
    """True when the value is an expression (variable/resource reference), not a literal."""
    v = _clean(v)
    return isinstance(v, str) and (v.startswith("${") or v.startswith("var.") or v.startswith("local."))


def blocks(body: dict, name: str) -> list[dict]:
    v = body.get(name)
    if v is None:
        return []
    if isinstance(v, dict):
        return [v]
    return [x for x in v if isinstance(x, dict)]


def attr(body: dict, name: str, default: Any = None) -> Any:
    v = body.get(name, default)
    if isinstance(v, list) and len(v) == 1 and not isinstance(v[0], dict):
        v = v[0]
    return _clean(v)


def walk(obj: Any):
    """Yield (key, value) for every attribute in a nested body."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from walk(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from walk(item)


def load_resources(directory: Path) -> tuple[list[Resource], list[str]]:
    resources: list[Resource] = []
    errors: list[str] = []
    for tf in sorted(directory.glob("*.tf")):
        try:
            data = hcl2.loads(tf.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{tf.name}: could not parse ({str(exc)[:120]})")
            continue
        for block in data.get("resource", []):
            for rtype, named in block.items():
                for rname, body in named.items():
                    if isinstance(body, dict):
                        resources.append(Resource(_clean(rtype), _clean(rname), body, tf.name))
    return resources, errors


def load_docs(directory: Path) -> list[tuple[str, dict]]:
    docs = []
    for tf in sorted(directory.glob("*.tf")):
        try:
            docs.append((tf.name, hcl2.loads(tf.read_text(encoding="utf-8"))))
        except Exception:  # noqa: BLE001 - parse errors are reported by load_resources
            continue
    return docs


ALLOWED_PROVIDERS = {"hashicorp/google", "hashicorp/google-beta", "hashicorp/random", "hashicorp/archive"}
_IMPLICIT_PROVIDERS = {"google", "google-beta", "random", "archive"}
_EXEC_TYPES = {"null_resource", "local_file", "local_sensitive_file"}


_FILE_FUNCS = re.compile(r"\b(file|filebase64|filebase64sha\d+|filemd5|filesha\d+|fileexists|fileset|templatefile)\(")
_PROVIDER_FORBIDDEN = {"credentials", "access_token", "impersonate_service_account", "impersonate_service_account_delegates",
                       "billing_project", "user_project_override", "request_reason", "universe_domain"}
_SECRET_VAR = re.compile(r"(password|passwd|secret|token|api_?key|private_?key|credential)", re.I)


def check_docs(docs: list[tuple[str, dict]]) -> list[Finding]:
    """Checks on raw HCL: anything that could run code on the machine that applies the plan."""
    out: list[Finding] = []
    for fname, doc in docs:
        if doc.get("module"):
            out.append(Finding("NO-MODULES", "FAIL", fname, "Modules pull code from outside this directory.",
                               "Inline the resources instead of using a module block."))
        for block in doc.get("data", []):
            for dtype in block:
                if _clean(dtype) == "external":
                    out.append(Finding("NO-EXEC", "FAIL", fname, "data \"external\" runs a program at plan time.",
                                       "Remove it."))
                if _clean(dtype) == "archive_file":
                    for _name, body in (block[dtype].items() if isinstance(block[dtype], dict) else []):
                        body = body if isinstance(body, dict) else {}
                        out_path = str(attr(body, "output_path", ""))
                        if body.get("source_file") or body.get("source_dir") or body.get("source_content_filename"):
                            out.append(Finding("ARCHIVE-LOCAL", "FAIL", fname,
                                               "archive_file reads files from the machine that runs Terraform.",
                                               "Use inline source { content = \"...\" filename = \"...\" } blocks only."))
                        if out_path.startswith(("/", "~")) or ".." in out_path or ":" in out_path:
                            out.append(Finding("ARCHIVE-PATH", "FAIL", fname, "archive_file output_path must be a plain relative path.",
                                               'Use output_path = "${path.module}/function-source.zip".'))
        from agents.deployer.guard import ALLOWED_DATA_TYPES  # late import: the deployer package imports this module

        for block in doc.get("data", []):
            for dtype in block:
                if _clean(dtype) not in ALLOWED_DATA_TYPES and _clean(dtype) != "external":
                    out.append(Finding("DATA-ALLOWLIST", "FAIL", fname, f"data \"{_clean(dtype)}\" is not an allowed lookup.",
                                       "Remove it. Only a few project lookups and archive_file are allowed."))
        for tblock in blocks({"terraform": doc.get("terraform", [])}, "terraform"):
            if fname != "_backend.tf" and (blocks(tblock, "backend") or blocks(tblock, "cloud")):  # _backend.tf is written by the platform
                out.append(Finding("NO-BACKEND", "FAIL", fname, "A backend block would send the state somewhere else.",
                                   "Remove the backend block. The platform stores state itself."))
        for pblock in doc.get("provider", []):
            for pname, body in (pblock.items() if isinstance(pblock, dict) else []):
                body = body if isinstance(body, dict) else {}
                for key in body:
                    if _clean(key) in _PROVIDER_FORBIDDEN:
                        out.append(Finding("PROVIDER-CONFIG", "FAIL", fname,
                                           f"provider \"{_clean(pname)}\" sets {_clean(key)}, which changes who or where Terraform acts.",
                                           "Keep only project = var.project_id and region = var.region in the provider block."))
                proj = _clean(body.get("project")) if "project" in body else None
                if isinstance(proj, str) and proj and not is_ref(proj):
                    out.append(Finding("PROVIDER-CONFIG", "FAIL", fname, "The provider block has a literal project.",
                                       "Use project = var.project_id."))
        for vblock in doc.get("variable", []):
            for vname, vbody in (vblock.items() if isinstance(vblock, dict) else []):
                default = _clean(vbody.get("default")) if isinstance(vbody, dict) and "default" in vbody else None
                if _SECRET_VAR.search(_clean(vname)) and isinstance(default, str) and default and not is_ref(default):
                    out.append(Finding("HARDCODED-SECRET", "FAIL", fname, f"Variable '{_clean(vname)}' has a literal secret as its default.",
                                       "Remove the default and mark the variable sensitive, or use random_password."))
        if _FILE_FUNCS.search(json.dumps(doc, default=str)):
            out.append(Finding("NO-LOCAL-FILES", "FAIL", fname, "file(), templatefile() and similar read files from the machine running Terraform.",
                               "Write the content inline in the configuration."))
        if any(_clean(k) == "provisioner" for k, _ in walk(doc.get("resource", []))):
            out.append(Finding("NO-EXEC", "FAIL", fname, "A provisioner block runs commands during apply.",
                               "Remove every provisioner block."))
        for tblock in blocks({"terraform": doc.get("terraform", [])}, "terraform"):
            for rp in blocks(tblock, "required_providers"):
                for pname, spec in rp.items():
                    if pname == "__is_block__":
                        continue
                    pname = _clean(pname)
                    source = _clean(spec.get("source")) if isinstance(spec, dict) else None
                    if (source and source not in ALLOWED_PROVIDERS) or (not source and pname not in _IMPLICIT_PROVIDERS):
                        out.append(Finding("PROVIDER-ALLOWLIST", "FAIL", fname,
                                           f"Provider '{source or pname}' is not allowed.",
                                           "Use only hashicorp/google, hashicorp/google-beta, hashicorp/random or hashicorp/archive."))
    return out


Rule = Callable[[list[Resource]], list[Finding]]


def _of(resources: list[Resource], rtype: str) -> list[Resource]:
    return [r for r in resources if r.type == rtype]


def rule_sql_private(resources):
    out = []
    for r in _of(resources, "google_sql_database_instance"):
        ipc = [ic for s in blocks(r.body, "settings") for ic in blocks(s, "ip_configuration")]
        private = any(attr(ic, "ipv4_enabled") is False and attr(ic, "private_network") for ic in ipc)
        if not private:
            out.append(Finding("SQL-PRIVATE", "FAIL", r.addr,
                               "Cloud SQL must use private IP only (ipv4_enabled=false and private_network set).",
                               "Add settings.ip_configuration { ipv4_enabled = false, private_network = <vpc id> }."))
    return out


def rule_sql_peering(resources):
    sqls = [r for r in _of(resources, "google_sql_database_instance")]
    if sqls and not _of(resources, "google_service_networking_connection"):
        return [Finding("SQL-PEERING", "FAIL", sqls[0].addr,
                        "Cloud SQL private IP needs private services access, but no google_service_networking_connection exists.",
                        "Add google_compute_global_address (VPC_PEERING) and google_service_networking_connection, and make the instance depend on it.")]
    return []


def rule_open_cidr(resources):
    out = []
    for r in resources:
        if r.type in ("google_compute_firewall", "google_compute_network_firewall_policy_rule") \
                and str(attr(r.body, "direction", "INGRESS")).upper() == "EGRESS":
            continue
        if any(_clean(v) == "0.0.0.0/0" for _, v in walk(r.body) if isinstance(v, (str, list)) for v in (v if isinstance(v, list) else [v])):
            out.append(Finding("OPEN-CIDR", "FAIL", r.addr, "Resource allows 0.0.0.0/0.",
                               "Restrict to specific CIDR ranges or use IAP/private access."))
    return out


def rule_public_iam(resources):
    out = []
    for r in resources:
        for k, v in walk(r.body):
            for item in (v if isinstance(v, list) else [v]):
                if _clean(item) in ("allUsers", "allAuthenticatedUsers"):
                    out.append(Finding("PUBLIC-IAM", "FAIL", r.addr, f"Grants access to {_clean(item)}.",
                                       "Grant to specific service accounts or groups instead."))
    return out


def rule_primitive_roles(resources):
    out = []
    for r in resources:
        for k, v in walk(r.body):
            for item in (v if isinstance(v, list) else [v]):
                if _clean(item) in ("roles/owner", "roles/editor"):
                    out.append(Finding("PRIMITIVE-ROLE", "FAIL", r.addr, f"Uses primitive role {_clean(item)}.",
                                       "Use a narrowly scoped predefined or custom role."))
    return out


def rule_sa_key(resources):
    return [Finding("SA-KEY", "FAIL", r.addr, "Service account keys are not allowed.",
                    "Remove it; use Workload Identity / attached service accounts.")
            for r in _of(resources, "google_service_account_key")]


def rule_bucket(resources):
    out = []
    for r in _of(resources, "google_storage_bucket"):
        if attr(r.body, "uniform_bucket_level_access") is not True:
            out.append(Finding("BUCKET-UBLA", "FAIL", r.addr, "Bucket must enable uniform bucket-level access.",
                               "Set uniform_bucket_level_access = true."))
        if str(attr(r.body, "public_access_prevention", "")).lower() != "enforced":
            out.append(Finding("BUCKET-PAP", "WARN", r.addr, "public_access_prevention is not 'enforced'.",
                               'Set public_access_prevention = "enforced".'))
    return out


_SECRET_KEYS = ("password", "secret", "private_key", "api_key", "token")


def rule_hardcoded_secret(resources):
    out = []
    for r in resources:
        if r.type in ("google_secret_manager_secret", "google_secret_manager_secret_iam_member"):
            continue
        for k, v in walk(r.body):
            kk = str(_clean(k)).lower()
            if any(s in kk for s in _SECRET_KEYS) and kk not in ("secret_id", "secret"):
                for item in (v if isinstance(v, list) else [v]):
                    item = _clean(item)
                    if isinstance(item, str) and item and not is_ref(item):
                        out.append(Finding("HARDCODED-SECRET", "FAIL", r.addr,
                                           f"Attribute '{kk}' looks like a hardcoded secret.",
                                           "Use a variable marked sensitive or read from Secret Manager."))
    return out


def rule_run_ingress(resources):
    out = []
    for r in _of(resources, "google_cloud_run_v2_service"):
        ing = attr(r.body, "ingress")
        if ing is None or str(ing) == "INGRESS_TRAFFIC_ALL":
            out.append(Finding("RUN-INGRESS", "WARN", r.addr, "Cloud Run ingress is public (default or ALL).",
                               "Use INGRESS_TRAFFIC_INTERNAL_ONLY or INTERNAL_LOAD_BALANCER unless public access is intended."))
    return out


_CMEK_HINT = {"google_sql_database_instance": "encryption_key_name", "google_storage_bucket": "encryption"}


def rule_cmek(resources):
    out = []
    for r in resources:
        key = _CMEK_HINT.get(r.type)
        if key and not r.body.get(key):
            out.append(Finding("CMEK", "WARN", r.addr, "No customer-managed encryption key configured.",
                               "Add a google_kms_crypto_key and reference it (encryption_key_name / encryption.default_kms_key_name)."))
    return out


_LABELLED = ("google_storage_bucket", "google_cloud_run_v2_service", "google_secret_manager_secret",
             "google_pubsub_topic", "google_bigquery_dataset", "google_compute_instance",
             "google_artifact_registry_repository", "google_cloud_run_v2_job", "google_pubsub_subscription",
             "google_bigquery_table", "google_dns_managed_zone", "google_workflows_workflow")


def rule_labels(resources):
    return [Finding("LABELS", "WARN", r.addr, "Missing labels (expected app = \"agentops\").",
                    "Add labels = merge(var.labels, { app = \"agentops\" }).")
            for r in resources if r.type in _LABELLED and not r.body.get("labels")]


def rule_hardcoded_project(resources):
    out = []
    for r in resources:
        p = attr(r.body, "project")
        if isinstance(p, str) and p and not is_ref(p):
            out.append(Finding("HARDCODED-PROJECT", "FAIL", r.addr, "Project ID is a literal string.", "Use var.project_id."))
    return out


def rule_gcp_only(resources):
    out = []
    for r in resources:
        if r.type in _EXEC_TYPES:
            out.append(Finding("NO-EXEC", "FAIL", r.addr, f"{r.type} is not allowed (can run code or write files).",
                               "Remove it."))
        elif not r.type.startswith(("google_", "random_")):
            out.append(Finding("NON-GCP-RESOURCE", "FAIL", r.addr, "Only GCP (google_*) resources are allowed.",
                               "Replace it with an equivalent Google Cloud resource."))
    return out


def rule_gke(resources):
    out = []
    for r in _of(resources, "google_container_cluster"):
        private = any(attr(p, "enable_private_nodes") is True for p in blocks(r.body, "private_cluster_config"))
        if not private:
            out.append(Finding("GKE-PRIVATE", "FAIL", r.addr, "GKE nodes must be private (no public node IPs).",
                               "Add private_cluster_config { enable_private_nodes = true } and use master_authorized_networks."))
        autopilot = attr(r.body, "enable_autopilot") is True
        if not autopilot and not blocks(r.body, "workload_identity_config"):
            out.append(Finding("GKE-WORKLOAD-IDENTITY", "WARN", r.addr, "Workload Identity is not enabled.",
                               'Add workload_identity_config { workload_pool = "${var.project_id}.svc.id.goog" }.'))
    for r in _of(resources, "google_container_node_pool"):
        if not any(attr(nc, "service_account") for nc in blocks(r.body, "node_config")):
            out.append(Finding("GKE-NODE-SA", "WARN", r.addr, "Node pool uses the default compute service account.",
                               "Create a least-privilege service account and set node_config.service_account."))
    return out


def rule_vm(resources):
    out = []
    for r in _of(resources, "google_compute_instance"):
        if any("access_config" in ni for ni in blocks(r.body, "network_interface")):
            out.append(Finding("VM-PUBLIC-IP", "FAIL", r.addr, "VM has an external IP (access_config).",
                               "Remove access_config; use IAP TCP forwarding or Cloud NAT for egress."))
        if not any(attr(sa, "email") for sa in blocks(r.body, "service_account")):
            out.append(Finding("VM-DEFAULT-SA", "FAIL", r.addr, "VM runs as the default compute service account.",
                               "Create a least-privilege google_service_account and set service_account { email = ... }."))
        if not blocks(r.body, "shielded_instance_config"):
            out.append(Finding("VM-SHIELDED", "WARN", r.addr, "Shielded VM options are not set.",
                               "Add shielded_instance_config { enable_secure_boot = true }."))
    return out


def rule_redis(resources):
    out = []
    for r in _of(resources, "google_redis_instance"):
        if not attr(r.body, "authorized_network"):
            out.append(Finding("REDIS-NETWORK", "FAIL", r.addr, "Redis instance is not attached to a VPC network.",
                               "Set authorized_network to the VPC (google_compute_network.<name>.id)."))
        if str(attr(r.body, "auth_enabled", "false")).lower() != "true":
            out.append(Finding("REDIS-AUTH", "WARN", r.addr, "Redis AUTH is not enabled.", "Set auth_enabled = true."))
        if str(attr(r.body, "transit_encryption_mode", "DISABLED")).upper() != "SERVER_AUTHENTICATION":
            out.append(Finding("REDIS-TLS", "WARN", r.addr, "In-transit encryption is off.",
                               'Set transit_encryption_mode = "SERVER_AUTHENTICATION".'))
    return out


def rule_external_address(resources):
    out = []
    for r in _of(resources, "google_compute_address"):
        if str(attr(r.body, "address_type", "EXTERNAL")).upper() != "INTERNAL":
            out.append(Finding("PUBLIC-IP", "FAIL", r.addr, "Reserves an external (public) IP address.",
                               'Set address_type = "INTERNAL" or remove the address.'))
    return out


def rule_dns_private(resources):
    return [Finding("DNS-PUBLIC", "WARN", r.addr, "DNS zone is not private.",
                    'Set visibility = "private" with private_visibility_config unless public DNS is intended.')
            for r in _of(resources, "google_dns_managed_zone")
            if str(attr(r.body, "visibility", "public")).lower() != "private"]


def rule_load_balancer(resources):
    out = []
    https = bool(_of(resources, "google_compute_target_https_proxy"))
    for r in _of(resources, "google_compute_global_forwarding_rule"):
        if not https and str(attr(r.body, "port_range", "")).strip() == "80":
            out.append(Finding("LB-HTTP", "WARN", r.addr, "The load balancer serves plain HTTP (no HTTPS proxy and certificate).",
                               "Add a target HTTPS proxy with a certificate for the real domain before using it for traffic."))
    for r in _of(resources, "google_compute_security_policy"):
        out.append(Finding("ARMOR-QUOTA", "FAIL", r.addr,
                           "This project has a quota of 0 for Cloud Armor security policies (SECURITY_POLICIES), so creating one fails with "
                           "'Quota SECURITY_POLICIES exceeded. Limit: 0'.",
                           "Remove the google_compute_security_policy and the security_policy setting on the backend service, and say in "
                           "README.md that Cloud Armor can be added after the Security policies quota is raised on the Quotas page."))
    return out


def _est_len(value) -> int:
    """Length of a name once Terraform fills it in: a random_id hex is 4 characters, any other reference is guessed at 12."""
    text = str(_clean(value))
    text = re.sub(r"\$\{\s*random_id\.[a-z0-9_]+\.hex\s*\}", "xxxx", text)
    return len(re.sub(r"\$\{[^}]*\}", "x" * 12, text))


def rule_name_limits(resources):
    """Google rejects a name outside its length range only at apply time, after other resources were already created."""
    limits = [("google_spanner_instance", "display_name", 4, 30), ("google_spanner_instance", "name", 2, 64),
              ("google_spanner_database", "name", 2, 30), ("google_service_account", "account_id", 6, 30),
              ("google_filestore_instance", "name", 1, 63), ("google_cloudfunctions2_function", "name", 1, 63),
              ("google_compute_vpn_tunnel", "name", 1, 63), ("google_compute_backend_service", "name", 1, 63),
              ("google_compute_global_forwarding_rule", "name", 1, 63), ("google_certificate_manager_certificate", "name", 1, 63),
              ("google_vpc_access_connector", "name", 1, 25),
              ("google_iam_workload_identity_pool", "workload_identity_pool_id", 4, 32),
              ("google_iam_workload_identity_pool_provider", "workload_identity_pool_provider_id", 4, 32),
              ("google_iam_workload_identity_pool", "display_name", 1, 32),
              ("google_iam_workload_identity_pool_provider", "display_name", 1, 32),
              ("google_clouddeploy_target", "name", 1, 63), ("google_clouddeploy_delivery_pipeline", "name", 1, 63),
              ("google_logging_project_bucket_config", "bucket_id", 1, 100),
              ("google_dataproc_cluster", "name", 2, 51), ("google_dataflow_job", "name", 1, 63),
              ("google_dataplex_lake", "name", 1, 63), ("google_bigtable_instance", "name", 6, 33),
              ("google_data_fusion_instance", "name", 1, 30), ("google_composer_environment", "name", 1, 40)]
    out = []
    for rtype, key, lo, hi in limits:
        for r in _of(resources, rtype):
            v = attr(r.body, key)
            if v is None:
                continue
            n = _est_len(v)
            if n < lo or n > hi:
                out.append(Finding("NAME-LENGTH", "FAIL", r.addr, f"{key} is about {n} characters, but Google allows {lo} to {hi}.",
                                   f"Shorten {key} to at most {hi} characters (the random suffix adds 5)."))
    return out


def rule_workflow(resources):
    """google_workflows_workflow protects itself by default, and a protected workflow cannot be destroyed."""
    return [Finding("WORKFLOW-DESTROY", "FAIL", r.addr, "deletion_protection is on (the provider default), so teardown fails.",
                    "Set deletion_protection = false.")
            for r in _of(resources, "google_workflows_workflow")
            if str(attr(r.body, "deletion_protection", "true")).lower() != "false"]


def rule_type_allowlist(resources):
    """A resource type the deploy guard would refuse. Catching it here lets the generator swap it before anything is planned."""
    from agents.deployer.guard import ALLOWED_TYPES  # imported late: the deployer package imports this module

    return [Finding("TYPE-ALLOWLIST", "FAIL", r.addr, f"{r.type} is not a resource type this platform can deploy.",
                    "Leave it out and list it under assumptions, or use a supported resource type instead.")
            for r in resources if r.type not in ALLOWED_TYPES]


def rule_spanner(resources):
    out = []
    for r in _of(resources, "google_spanner_instance"):
        if str(attr(r.body, "force_destroy", "false")).lower() != "true":
            out.append(Finding("SPANNER-DESTROY", "FAIL", r.addr,
                               "force_destroy is not true, so deleting an instance that has backups fails.",
                               'Set force_destroy = true and default_backup_schedule_type = "NONE".'))
    if any(blocks(r.body, "encryption_config") for r in _of(resources, "google_spanner_database")) \
            and not _of(resources, "google_project_service_identity"):
        r = next(r for r in _of(resources, "google_spanner_database") if blocks(r.body, "encryption_config"))
        out.append(Finding("SPANNER-CMEK-AGENT", "FAIL", r.addr,
                           "The Spanner service agent does not exist until it is created, so granting it the key fails at deploy.",
                           'Add google_project_service_identity (provider = google-beta, service = "spanner.googleapis.com") and grant '
                           "roles/cloudkms.cryptoKeyEncrypterDecrypter to serviceAccount:${...email} before the database."))
    for r in _of(resources, "google_spanner_database"):
        if str(attr(r.body, "deletion_protection", "true")).lower() != "false":
            out.append(Finding("SPANNER-DESTROY", "FAIL", r.addr, "deletion_protection is on (the provider default), so teardown fails.",
                               "Set deletion_protection = false."))
    for r in _of(resources, "google_spanner_instance"):
        if not attr(r.body, "processing_units") and not attr(r.body, "num_nodes"):
            out.append(Finding("SPANNER-SIZE", "WARN", r.addr, "No size set.", "Set processing_units = 100 for the smallest instance."))
        else:
            try:
                big = int(str(attr(r.body, "num_nodes", "0"))) > 0 or int(str(attr(r.body, "processing_units", "100"))) > 300
            except ValueError:
                big = False
            if big:
                out.append(Finding("SPANNER-SIZE", "WARN", r.addr, "Larger than needed for a sandbox.", "Use processing_units = 100."))
    return out


_NEEDS_API_ORDER = ("google_spanner_instance", "google_cloudfunctions2_function", "google_filestore_instance",
                    "google_network_connectivity_hub", "google_network_connectivity_spoke",
                    "google_monitoring_uptime_check_config", "google_monitoring_dashboard",
                    "google_certificate_manager_dns_authorization", "google_certificate_manager_certificate",
                    "google_compute_security_policy", "google_compute_region_network_endpoint_group",
                    "google_iam_workload_identity_pool", "google_pubsub_schema", "google_monitoring_custom_service",
                    "google_healthcare_dataset", "google_clouddeploy_target", "google_clouddeploy_delivery_pipeline",
                    "google_compute_network_firewall_policy",
                    "google_dataproc_cluster", "google_dataflow_job", "google_dataplex_lake",
                    "google_bigquery_analytics_hub_data_exchange", "google_bigtable_instance",
                    "google_data_fusion_instance", "google_composer_environment")


def rule_api_order(resources):
    """A resource created in the same apply as the API it needs can run before the API is on, and Google answers 403 or 404."""
    out = []
    for r in resources:
        if r.type in _NEEDS_API_ORDER and "google_project_service" not in json.dumps(r.body.get("depends_on", ""), default=str):
            out.append(Finding("API-ORDER", "FAIL", r.addr, "It does not wait for its API to be enabled.",
                               "Add depends_on = [google_project_service.<name>] for the API this resource needs."))
    return out


def rule_function(resources):
    out = []
    members = [r for r in _of(resources, "google_project_iam_member") if "cloudbuild.builds.builder" in str(attr(r.body, "role", ""))]
    for r in _of(resources, "google_cloudfunctions2_function"):
        if not any(attr(b, "service_account") for b in blocks(r.body, "build_config")) or not members:
            out.append(Finding("FUNC-BUILD-SA", "FAIL", r.addr,
                               "The build has no service account with permission to build. In current projects the default one has none, "
                               "so the deploy fails with 'missing permission on the build service account'.",
                               "Create a build service account, grant it roles/cloudbuild.builds.builder with google_project_iam_member, "
                               "set build_config.service_account = google_service_account.<build>.id and make the function depend on the grant."))
    for r in _of(resources, "google_cloudfunctions2_function"):
        sc = blocks(r.body, "service_config")
        if not any(attr(x, "service_account_email") for x in sc):
            out.append(Finding("FUNC-DEFAULT-SA", "WARN", r.addr, "The function runs as the default compute service account.",
                               "Create a dedicated service account and set service_config.service_account_email."))
        ing = [str(attr(x, "ingress_settings", "ALLOW_ALL")) for x in sc] or ["ALLOW_ALL"]
        if "ALLOW_ALL" in ing:
            out.append(Finding("FUNC-INGRESS", "WARN", r.addr, "The function accepts traffic from the internet.",
                               'Set service_config.ingress_settings = "ALLOW_INTERNAL_ONLY" unless public access is intended.'))
    for r in _of(resources, "google_cloudfunctions2_function_iam_member"):
        if str(attr(r.body, "member", "")) in ("allUsers", "allAuthenticatedUsers"):
            out.append(Finding("FUNC-PUBLIC", "FAIL", r.addr, "The function is open to everyone.", "Grant a service account instead."))
    return out


def rule_vpn(resources):
    out = []
    for r in _of(resources, "google_compute_vpn_tunnel"):
        if str(attr(r.body, "ike_version", "2")) != "2":
            out.append(Finding("VPN-IKE", "WARN", r.addr, "IKEv1 is weaker.", "Set ike_version = 2."))
    for r in _of(resources, "google_compute_ha_vpn_gateway"):
        if not attr(r.body, "network"):
            out.append(Finding("VPN-NETWORK", "FAIL", r.addr, "The HA VPN gateway has no network.", "Set network to a VPC."))
    return out


def rule_filestore(resources):
    out = []
    for r in _of(resources, "google_filestore_instance"):
        if not any(attr(n, "network") for n in blocks(r.body, "networks")):
            out.append(Finding("FILESTORE-NETWORK", "FAIL", r.addr, "No VPC network set for the share.",
                               "Add networks { network = google_compute_network.<name>.name modes = [\"MODE_IPV4\"] }."))
        if str(attr(r.body, "deletion_protection_enabled", "false")).lower() == "true":
            out.append(Finding("FILESTORE-DESTROY", "FAIL", r.addr, "Deletion protection is on, so teardown fails.",
                               "Set deletion_protection_enabled = false."))
    return out


def rule_direct_vpc_egress(resources):
    """Cloud Run Direct VPC egress holds its subnet for up to two hours after the service is deleted, so the sandbox cannot be cleaned."""
    out = []
    for r in resources:
        if r.type in ("google_cloud_run_v2_service", "google_cloud_run_v2_job") and "network_interfaces" in json.dumps(r.body, default=str):
            out.append(Finding("RUN-DIRECT-EGRESS", "FAIL", r.addr,
                               "Direct VPC egress keeps its subnet busy for up to 2 hours after deletion, so the VPC cannot be removed.",
                               "Use a google_vpc_access_connector and vpc_access { connector = ... egress = \"PRIVATE_RANGES_ONLY\" }."))
    return out


def rule_instance_template(resources):
    """A managed instance group clones its template, so one unsafe template makes every VM unsafe."""
    out = []
    for r in _of(resources, "google_compute_instance_template"):
        if any("access_config" in ni for ni in blocks(r.body, "network_interface")):
            out.append(Finding("VM-PUBLIC-IP", "FAIL", r.addr, "The template gives every VM an external IP (access_config).",
                               "Remove access_config from network_interface."))
        if not any(attr(sa, "email") for sa in blocks(r.body, "service_account")):
            out.append(Finding("VM-DEFAULT-SA", "FAIL", r.addr, "The template runs its VMs as the default compute service account.",
                               "Create a least-privilege google_service_account and set service_account { email = ... }."))
        if not blocks(r.body, "shielded_instance_config"):
            out.append(Finding("VM-SHIELDED", "WARN", r.addr, "Shielded VM options are not set.",
                               "Add shielded_instance_config { enable_secure_boot = true }."))
    return out


def rule_forwarding_rule(resources):
    """A regional forwarding rule defaults to EXTERNAL, which would publish the backends on a public IP."""
    out = []
    for r in _of(resources, "google_compute_forwarding_rule"):
        scheme = str(_clean(attr(r.body, "load_balancing_scheme", "EXTERNAL"))).upper()
        if not scheme.startswith("INTERNAL"):
            out.append(Finding("LB-EXTERNAL", "FAIL", r.addr, "The forwarding rule is external (a public IP).",
                               'Set load_balancing_scheme = "INTERNAL" (and network, subnetwork) for an internal load balancer.'))
    return out


def rule_peering(resources):
    """VPC peering is two-sided, and Google rejects peering calls on the same VPC that run at the same time."""
    out = []
    peers = _of(resources, "google_compute_network_peering")
    if len(peers) == 1:
        out.append(Finding("PEERING-ONE-SIDED", "WARN", peers[0].addr, "Only one side of the peering exists, so it stays INACTIVE.",
                           "Create the matching google_compute_network_peering in the other VPC."))
    ordered = sum(1 for p in peers if "google_compute_network_peering" in json.dumps(p.body.get("depends_on", ""), default=str))
    if len(peers) >= 2 and ordered < len(peers) - 1:
        out.append(Finding("PEERING-ORDER", "FAIL", peers[-1].addr,
                           "The peerings are created at the same time, and Google fails one with 'operation in progress'.",
                           "Make each later google_compute_network_peering depends_on the earlier one."))
    return out


def rule_ncc(resources):
    out = []
    for r in _of(resources, "google_network_connectivity_spoke"):
        if not attr(r.body, "hub"):
            out.append(Finding("NCC-HUB", "FAIL", r.addr, "The spoke is not attached to a hub.",
                               "Set hub = google_network_connectivity_hub.<name>.id."))
        if str(_clean(attr(r.body, "location", ""))).lower() != "global":
            out.append(Finding("NCC-LOCATION", "FAIL", r.addr, "A VPC spoke must be in the global location.", 'Set location = "global".'))
        if not blocks(r.body, "linked_vpc_network"):
            out.append(Finding("NCC-SPOKE-TARGET", "FAIL", r.addr, "The spoke links nothing.",
                               "Add linked_vpc_network { uri = google_compute_network.<name>.self_link }."))
    return out


def rule_bq_subscription(resources):
    """A BigQuery subscription is rejected at creation unless the Pub/Sub service agent can already write to the table."""
    out = []
    for r in _of(resources, "google_pubsub_subscription"):
        if blocks(r.body, "bigquery_config") and "google_bigquery_dataset_iam_member" not in json.dumps(r.body.get("depends_on", ""), default=str):
            out.append(Finding("BQ-SUB-ORDER", "FAIL", r.addr,
                               "The subscription does not wait for the Pub/Sub service agent to get write access to BigQuery.",
                               "Grant roles/bigquery.dataEditor and roles/bigquery.metadataViewer with google_bigquery_dataset_iam_member "
                               "and add them to depends_on."))
    return out


def rule_gcs_subscription(resources):
    """A Cloud Storage subscription is rejected at creation unless the Pub/Sub service agent can already write to the bucket."""
    out = []
    for r in _of(resources, "google_pubsub_subscription"):
        if blocks(r.body, "cloud_storage_config"):
            if "google_storage_bucket_iam_member" not in json.dumps(r.body.get("depends_on", ""), default=str):
                out.append(Finding("GCS-SUB-ORDER", "FAIL", r.addr,
                                   "The subscription does not wait for the Pub/Sub service agent to get write access to the bucket.",
                                   "Grant roles/storage.objectCreator and roles/storage.legacyBucketReader with google_storage_bucket_iam_member "
                                   "(member = the google_project_service_identity pubsub email) and add them to depends_on."))
            if not _REF.search(str(attr(_first(r.body, "cloud_storage_config"), "bucket", ""))):
                out.append(Finding("GCS-SUB-BUCKET", "FAIL", r.addr, "The subscription names its bucket by a typed string.",
                                   "Set cloud_storage_config { bucket = google_storage_bucket.<name>.name }."))
    return out


def rule_wif(resources):
    """Workload Identity Federation: a provider without a condition lets ANY GitHub repository mint tokens for the pool."""
    out = []
    for r in _of(resources, "google_iam_workload_identity_pool_provider"):
        if not attr(r.body, "attribute_condition"):
            out.append(Finding("WIF-CONDITION", "FAIL", r.addr,
                               "The provider has no attribute_condition, so any repository on GitHub could use this pool.",
                               "Set attribute_condition = \"assertion.repository == 'owner/repo'\" (single quotes inside)."))
    for r in _of(resources, "google_service_account_iam_member"):
        member = str(attr(r.body, "member", ""))
        if "principalSet://" in member and "/attribute." not in member:
            out.append(Finding("WIF-BINDING", "FAIL", r.addr,
                               "The principalSet is not limited to one attribute value, so every identity in the pool is allowed.",
                               "Use member = \"principalSet://iam.googleapis.com/${pool.name}/attribute.repository/owner/repo\"."))
        if "principalSet://" in member and member.rstrip("}\"").endswith("/*"):
            out.append(Finding("WIF-BINDING", "FAIL", r.addr, "The principalSet ends in a wildcard.",
                               "Name the exact repository in the member."))
    return out


_PSC_TARGETS = ("all-apis", "vpc-sc")


def rule_psc(resources):
    """A Private Service Connect endpoint for Google APIs is a global forwarding rule with strict naming and no load balancing scheme."""
    out = []
    for r in _of(resources, "google_compute_global_forwarding_rule"):
        if str(attr(r.body, "target", "")).strip('"') not in _PSC_TARGETS:
            continue
        if "load_balancing_scheme" not in r.body or str(attr(r.body, "load_balancing_scheme", "x")) != "":
            out.append(Finding("PSC-SCHEME", "FAIL", r.addr,
                               "A Private Service Connect endpoint must set load_balancing_scheme = \"\" (empty).",
                               'Set load_balancing_scheme = "" together with target = "all-apis", network and ip_address.'))
        name = re.sub(r"\$\{\s*random_id\.[a-z0-9_]+\.hex\s*\}", "abcd", str(attr(r.body, "name", "")))
        if not re.fullmatch(r"[a-z][a-z0-9]{0,19}", name):
            out.append(Finding("PSC-NAME", "FAIL", r.addr,
                               "A Private Service Connect endpoint name may only use lowercase letters and digits (no hyphens), 20 characters at most.",
                               'Use name = "psc${random_id.suffix.hex}".'))
        if not attr(r.body, "network") or not attr(r.body, "ip_address"):
            out.append(Finding("PSC-ADDRESS", "FAIL", r.addr, "The endpoint needs a network and a reserved internal address.",
                               "Set network = <vpc>.id and ip_address = <global address with purpose PRIVATE_SERVICE_CONNECT>.id."))
    for r in _of(resources, "google_compute_global_address"):
        if str(attr(r.body, "purpose", "")).upper() == "PRIVATE_SERVICE_CONNECT" and str(attr(r.body, "address_type", "")).upper() != "INTERNAL":
            out.append(Finding("PSC-ADDRESS", "FAIL", r.addr, "A Private Service Connect address must be INTERNAL.", 'Set address_type = "INTERNAL".'))
    return out


def rule_firewall_policy_order(resources):
    """Google serialises changes to one firewall policy; rules created at the same time fail with 'operation in progress'."""
    out = []
    rules = _of(resources, "google_compute_network_firewall_policy_rule")
    ordered = sum(1 for p in rules if "google_compute_network_firewall_policy_rule" in json.dumps(p.body.get("depends_on", ""), default=str))
    if len(rules) >= 2 and ordered < len(rules) - 1:
        out.append(Finding("FWPOLICY-ORDER", "FAIL", rules[-1].addr,
                           "The policy rules are created at the same time, and Google fails one with 'operation in progress'.",
                           "Make each later rule depends_on the earlier one, and the association depends_on the last rule."))
    for a in _of(resources, "google_compute_network_firewall_policy_association"):
        if rules and "google_compute_network_firewall_policy_rule" not in json.dumps(a.body.get("depends_on", ""), default=str):
            out.append(Finding("FWPOLICY-ORDER", "FAIL", a.addr, "The association is created while rules are still being added.",
                               "Add depends_on = [google_compute_network_firewall_policy_rule.<last rule>]."))
    for r in rules:
        if str(attr(r.body, "action", "")).lower() == "allow" and str(attr(r.body, "direction", "INGRESS")).upper() == "INGRESS" \
                and not blocks(r.body, "match"):
            out.append(Finding("FWPOLICY-MATCH", "FAIL", r.addr, "The rule has no match block.", "Add match { src_ip_ranges = [...] layer4_configs {...} }."))
    return out


def rule_instance_schedule(resources):
    """An instance schedule only works when the Compute Engine service agent may start and stop VMs, and it is checked when the VM is created."""
    out = []
    policies = {r.name for r in _of(resources, "google_compute_resource_policy") if blocks(r.body, "instance_schedule_policy")}
    if not policies:
        return out
    granted = any("compute-system.iam.gserviceaccount.com" in json.dumps(r.body, default=str)
                  and "instanceAdmin" in json.dumps(r.body, default=str)
                  for r in _of(resources, "google_project_iam_member"))
    for r in _of(resources, "google_compute_instance"):
        refs = json.dumps(r.body.get("resource_policies", ""), default=str)
        if any(f"google_compute_resource_policy.{p}" in refs for p in policies):
            if not granted:
                out.append(Finding("SCHEDULE-AGENT-GRANT", "FAIL", r.addr,
                                   "The Compute Engine service agent is not allowed to start and stop VMs, so attaching the schedule fails.",
                                   'Grant roles/compute.instanceAdmin.v1 to member = "serviceAccount:service-${data.google_project.this.number}'
                                   '@compute-system.iam.gserviceaccount.com" with google_project_iam_member, and make the VM depends_on it.'))
            elif "google_project_iam_member" not in json.dumps(r.body.get("depends_on", ""), default=str):
                out.append(Finding("SCHEDULE-AGENT-GRANT", "FAIL", r.addr, "The VM does not wait for the service agent grant.",
                                   "Add depends_on = [google_project_iam_member.<grant>]."))
    return out


def rule_snapshot_policy(resources):
    out = []
    for r in _of(resources, "google_compute_resource_policy"):
        for sp in blocks(r.body, "snapshot_schedule_policy"):
            props = blocks(sp, "snapshot_properties")
            if not any(attr(p, "storage_locations") for p in props):
                out.append(Finding("SNAPSHOT-LOCATION", "WARN", r.addr,
                                   "Snapshots go to a multi-region location (for example asia) unless storage_locations is set.",
                                   "Add snapshot_properties { storage_locations = [var.region] }."))
            for rp in blocks(sp, "retention_policy"):
                if str(attr(rp, "on_source_disk_delete", "KEEP_AUTO_SNAPSHOTS")) == "KEEP_AUTO_SNAPSHOTS":
                    out.append(Finding("SNAPSHOT-KEEP", "FAIL", r.addr,
                                       "Snapshots are kept after the disk is deleted, so teardown leaves them behind.",
                                       'Set on_source_disk_delete = "APPLY_RETENTION_POLICY".'))
    return out


def rule_pubsub_schema(resources):
    out = []
    schemas = _of(resources, "google_pubsub_schema")
    for r in _of(resources, "google_pubsub_topic"):
        for ss in blocks(r.body, "schema_settings"):
            if not _REF.search(str(ss.get("schema", ""))):
                out.append(Finding("PUBSUB-SCHEMA-REF", "FAIL", r.addr,
                                   "schema_settings.schema is a typed name, so the topic can be created before the schema exists.",
                                   "Set schema = google_pubsub_schema.<name>.id."))
    for r in schemas:
        if not attr(r.body, "definition"):
            out.append(Finding("PUBSUB-SCHEMA-DEF", "FAIL", r.addr, "The schema has no definition.", "Set definition = jsonencode({...}) for an AVRO schema."))
    return out


def rule_audit_logging(resources):
    out = []
    for r in _of(resources, "google_logging_project_sink"):
        dest = str(attr(r.body, "destination", ""))
        if "buckets/" in dest and "logging.googleapis.com" in dest.split("/")[0] and not _REF.search(dest):
            out.append(Finding("SINK-BUCKET-REF", "FAIL", r.addr,
                               "The sink names its log bucket by a typed path, so it can be created before the bucket.",
                               'Set destination = "logging.googleapis.com/${google_logging_project_bucket_config.<name>.id}".'))
    return out


def rule_dns_peering(resources):
    out = []
    for r in _of(resources, "google_dns_managed_zone"):
        if blocks(r.body, "peering_config") and not blocks(r.body, "private_visibility_config"):
            out.append(Finding("DNS-PEERING-NETWORK", "FAIL", r.addr,
                               "A peering zone needs private_visibility_config with the VPC that should use it.",
                               "Add private_visibility_config { networks { network_url = <consumer vpc>.id } }."))
    return out


def rule_gke_pool(resources):
    out = []
    pools = _of(resources, "google_container_node_pool")
    roles = " ".join(str(attr(m.body, "role", "")) for m in _of(resources, "google_project_iam_member"))
    if pools and "container.defaultNodeServiceAccount" not in roles and "logging.logWriter" not in roles:
        out.append(Finding("GKE-NODE-ROLES", "FAIL", pools[0].addr,
                           "The node service account has no role, so nodes cannot write logs or pull images and the pool never turns healthy.",
                           "Grant roles/container.defaultNodeServiceAccount to the node service account with google_project_iam_member."))
    for r in _of(resources, "google_container_cluster") + pools:
        if r.type == "google_container_cluster" and str(attr(r.body, "enable_autopilot", "false")).lower() == "true":
            continue
        ncs = blocks(r.body, "node_config")
        disk_ok = bool(ncs) and all(str(attr(nc, "disk_type", "")).strip('"') == "pd-standard"
                                    and str(attr(nc, "disk_size_gb", "100")).isdigit() and int(str(attr(nc, "disk_size_gb", "100"))) <= 50
                                    for nc in ncs)
        if not disk_ok:
            out.append(Finding("GKE-DISK", "FAIL", r.addr,
                               "The node disks are not small standard disks. The default is 100 GB of SSD per node, and the sandbox quota is 250 GB of "
                               "SSD per region, so the deploy fails with 'Quota SSD_TOTAL_GB exceeded'.",
                               'In node_config set disk_size_gb = 30 and disk_type = "pd-standard" (on the cluster as well, for its temporary default pool).'))
        if r.type == "google_container_cluster" and not re.search(r'-[a-f]"?$', str(attr(r.body, "location", "")).strip()):
            out.append(Finding("GKE-ZONAL", "FAIL", r.addr,
                               "The cluster location is a whole region, so nodes are created in 3 zones and use 3 times the quota.",
                               'Use a single zone, for example location = "${var.region}-a".'))
    for r in _of(resources, "google_container_node_pool"):
        if not blocks(r.body, "management"):
            out.append(Finding("GKE-POOL-MGMT", "WARN", r.addr, "Auto-repair and auto-upgrade are not set.",
                               "Add management { auto_repair = true auto_upgrade = true }."))
        if not any(blocks(nc, "workload_metadata_config") for nc in blocks(r.body, "node_config")):
            out.append(Finding("GKE-POOL-METADATA", "WARN", r.addr, "The metadata server is not restricted to Workload Identity.",
                               'Add node_config { workload_metadata_config { mode = "GKE_METADATA" } }.'))
        try:
            if int(str(attr(r.body, "node_count", "1"))) > 3:
                out.append(Finding("GKE-POOL-SIZE", "WARN", r.addr, "More than 3 nodes in a sandbox pool.", "Use node_count = 1 or 2."))
        except ValueError:
            pass
    return out


def rule_runs_as_own_sa(resources):
    out = []
    for r in _of(resources, "google_workflows_workflow") + _of(resources, "google_eventarc_trigger"):
        if not attr(r.body, "service_account"):
            out.append(Finding("RUNS-AS-DEFAULT-SA", "WARN", r.addr, "No service_account set, so it runs as a default identity.",
                               "Create a dedicated service account with only the roles it needs and set service_account."))
    return out


def rule_firestore(resources):
    return [Finding("FIRESTORE-DESTROY", "FAIL", r.addr, 'deletion_policy is not "DELETE", so teardown leaves the database behind.',
                    'Set deletion_policy = "DELETE" and delete_protection_state = "DELETE_PROTECTION_DISABLED".')
            for r in _of(resources, "google_firestore_database") if str(attr(r.body, "deletion_policy", "ABANDON")) != "DELETE"]


_IAM_TARGETS = ("topic", "subscription", "bucket", "dataset_id", "secret_id", "repository", "service_account_id", "name",
                "database", "instance", "cloud_function", "service", "subnetwork")
_OWN_NAMES = ("name", "bucket", "account_id", "dataset_id", "secret_id", "repository_id", "topic_id", "subscription_id")
_REF = re.compile(r"google_[a-z0-9_]+\.[a-z0-9_]+")


def rule_literal_iam_targets(resources):
    """An IAM member that names its target as a string instead of referencing it runs in parallel with the target's
    creation and fails with 404. Only targets that this same config creates are flagged."""
    created = {}
    for r in resources:
        if r.type.endswith(("_iam_member", "_iam_binding")):
            continue
        for key in _OWN_NAMES:
            v = attr(r.body, key)
            if isinstance(v, str) and v:
                created.setdefault(v.rsplit("/", 1)[-1], r.addr)
    out = []
    for r in resources:
        if not r.type.endswith(("_iam_member", "_iam_binding")):
            continue
        for key in _IAM_TARGETS:
            v = attr(r.body, key)
            if isinstance(v, str) and not _REF.search(v) and v.rsplit("/", 1)[-1] in created:
                out.append(Finding("IAM-LITERAL-TARGET", "FAIL", r.addr,
                                   f'{key} is the typed name "{v}" of {created[v.rsplit("/", 1)[-1]]}, so Terraform cannot order them.',
                                   f"Set {key} = {created[v.rsplit('/', 1)[-1]]}.<attribute> so the IAM member waits for it."))
    return out


# The attribute that holds the name Terraform sends to Google, per resource type. A fixed value collides with a leftover or
# another user's run (and deleted Cloud SQL names stay blocked for about a week), so each must carry the run's random suffix.
_NAME_ATTR = {
    "google_storage_bucket": "name", "google_pubsub_topic": "name", "google_pubsub_subscription": "name",
    "google_sql_database_instance": "name", "google_service_account": "account_id", "google_compute_network": "name",
    "google_compute_subnetwork": "name", "google_compute_router": "name", "google_compute_router_nat": "name",
    "google_compute_firewall": "name", "google_compute_instance": "name", "google_compute_global_address": "name",
    "google_cloud_run_v2_service": "name", "google_cloud_run_v2_job": "name", "google_cloud_scheduler_job": "name",
    "google_workflows_workflow": "name", "google_cloud_tasks_queue": "name", "google_secret_manager_secret": "secret_id",
    "google_bigquery_dataset": "dataset_id", "google_kms_key_ring": "name", "google_dns_managed_zone": "name",
    "google_artifact_registry_repository": "repository_id", "google_logging_project_sink": "name",
    "google_container_cluster": "name", "google_redis_instance": "name", "google_vpc_access_connector": "name",
    "google_compute_backend_service": "name", "google_compute_url_map": "name", "google_compute_target_http_proxy": "name",
    "google_compute_target_https_proxy": "name", "google_compute_global_forwarding_rule": "name",
    "google_compute_region_network_endpoint_group": "name", "google_compute_security_policy": "name",
    "google_spanner_instance": "name", "google_spanner_database": "name", "google_cloudfunctions2_function": "name",
    "google_filestore_instance": "name", "google_compute_ha_vpn_gateway": "name", "google_compute_vpn_tunnel": "name",
    "google_container_node_pool": "name", "google_certificate_manager_certificate": "name",
    "google_certificate_manager_dns_authorization": "name", "google_certificate_manager_certificate_map": "name",
    "google_compute_instance_template": "name", "google_compute_region_instance_group_manager": "name",
    "google_compute_region_health_check": "name", "google_compute_region_backend_service": "name",
    "google_compute_forwarding_rule": "name", "google_network_connectivity_hub": "name", "google_network_connectivity_spoke": "name",
    "google_iam_workload_identity_pool": "workload_identity_pool_id", "google_compute_disk": "name",
    "google_compute_resource_policy": "name", "google_pubsub_schema": "name", "google_monitoring_custom_service": "service_id",
    "google_healthcare_dataset": "name", "google_compute_network_firewall_policy": "name",
    "google_clouddeploy_target": "name", "google_clouddeploy_delivery_pipeline": "name",
    "google_logging_project_bucket_config": "bucket_id",
    "google_dataproc_cluster": "name", "google_dataflow_job": "name", "google_dataplex_lake": "name",
    "google_bigquery_analytics_hub_data_exchange": "data_exchange_id", "google_bigquery_analytics_hub_listing": "listing_id",
    "google_bigtable_instance": "name", "google_data_fusion_instance": "name", "google_composer_environment": "name",
}


def rule_unique_names(resources, request=""):
    out = []
    wanted = (request or "").lower()
    for r in resources:
        key = _NAME_ATTR.get(r.type)
        if not key:
            continue
        v = _clean(attr(r.body, key))
        if v is None:
            continue  # no name set: Google or Terraform generates a unique one
        text = str(v)
        if "random_id" in text or text.startswith("local."):
            continue  # a local is assumed to carry the suffix (the config's own locals are not resolved here)
        if text.lower() in wanted:
            continue  # the person asked for exactly this name; the deploy planner checks it is free
        out.append(Finding("UNIQUE-NAME", "FAIL", r.addr,
                           f'{key} is "{text}", which is the same on every deployment and can collide with a leftover or another run.',
                           f'Add one random_id (byte_length = 2) and set {key} = "<short-name>-${{random_id.suffix.hex}}".'))
    return out


def _first(body, name):
    found = blocks(body, name)
    return found[0] if found else {}


def rule_dataproc(resources):
    out = []
    has_fw = bool(_of(resources, "google_compute_firewall") or _of(resources, "google_compute_network_firewall_policy_rule"))
    for r in _of(resources, "google_dataproc_cluster"):
        cc = _first(r.body, "cluster_config")
        gce = _first(cc, "gce_cluster_config")
        if str(attr(gce, "internal_ip_only", "")).strip('"').lower() != "true" or not attr(gce, "subnetwork"):
            out.append(Finding("DATAPROC-NETWORK", "FAIL", r.addr, "The cluster is not private on its own subnet.",
                               "In gce_cluster_config set subnetwork = google_compute_subnetwork.<name>.id and internal_ip_only = true (the subnet needs private_ip_google_access)."))
        if not attr(gce, "service_account"):
            out.append(Finding("DATAPROC-SA", "FAIL", r.addr, "The cluster uses the default Compute service account.",
                               "Create a google_service_account, give it roles/dataproc.worker, and set gce_cluster_config.service_account."))
        for key in ("staging_bucket", "temp_bucket"):
            if not _REF.search(str(attr(cc, key, ""))):
                out.append(Finding("DATAPROC-BUCKET", "FAIL", r.addr,
                                   f"{key} is not a bucket of this design, so Dataproc creates its own and leaves it behind on delete.",
                                   f"Create a google_storage_bucket with force_destroy = true and set cluster_config.{key} = google_storage_bucket.<name>.name."))
        workers = _first(cc, "worker_config")
        if str(attr(workers, "num_instances", "0")).strip('"') not in ("0", ""):
            out.append(Finding("DATAPROC-SINGLE", "FAIL", r.addr, "The cluster has worker nodes, which costs several times more.",
                               'Use one master only: master_config num_instances = 1 and software_config override_properties = { "dataproc:dataproc.allow.zero.workers" = "true" }.'))
        elif "allow.zero.workers" not in json.dumps(cc, default=str):
            out.append(Finding("DATAPROC-SINGLE", "FAIL", r.addr, "A cluster without workers needs the single-node property.",
                               'Add software_config { override_properties = { "dataproc:dataproc.allow.zero.workers" = "true" } }.'))
        if not has_fw:
            out.append(Finding("DATAPROC-FIREWALL", "FAIL", r.addr, "No firewall rule lets the cluster nodes talk to each other, so creation fails.",
                               "Add a google_compute_firewall allowing tcp, udp and icmp from the subnet range to the subnet range (direction INGRESS)."))
    return out


def rule_dataflow(resources):
    out = []
    for r in _of(resources, "google_dataflow_job"):
        if not _REF.search(str(attr(r.body, "temp_gcs_location", ""))) and "gs://" not in str(attr(r.body, "temp_gcs_location", "")):
            out.append(Finding("DATAFLOW-TEMP", "FAIL", r.addr, "The job has no temp_gcs_location.", "Set temp_gcs_location = \"gs://${google_storage_bucket.<name>.name}/tmp\"."))
        elif "gs://" in str(attr(r.body, "temp_gcs_location", "")) and not _REF.search(str(attr(r.body, "temp_gcs_location", ""))):
            out.append(Finding("DATAFLOW-TEMP", "FAIL", r.addr, "temp_gcs_location is a typed bucket name, so the job can start before the bucket exists.",
                               "Use gs://${google_storage_bucket.<name>.name}/tmp."))
        if not attr(r.body, "service_account_email"):
            out.append(Finding("DATAFLOW-SA", "FAIL", r.addr, "The workers use the default Compute service account.",
                               "Create a service account with roles/dataflow.worker and set service_account_email."))
        if not attr(r.body, "subnetwork"):
            out.append(Finding("DATAFLOW-NETWORK", "FAIL", r.addr, "No subnetwork is set, so Dataflow looks for the default network that this project does not have.",
                               "Set subnetwork = google_compute_subnetwork.<name>.self_link and ip_configuration = \"WORKER_IP_PRIVATE\"."))
        if str(attr(r.body, "on_delete", "")).strip('"') != "cancel":
            out.append(Finding("DATAFLOW-DELETE", "FAIL", r.addr, "The job would keep running after delete (on_delete is not cancel).", 'Set on_delete = "cancel".'))
        if not any(i.type == "google_project_service_identity" and "dataflow" in str(attr(i.body, "service", "")) for i in resources):
            out.append(Finding("DATAFLOW-AGENT", "FAIL", r.addr, "No Dataflow service identity: in a project that never used Dataflow the service agent does not exist yet, and the job fails with 'service agent cannot access the worker service account'.",
                               'Add google_project_service_identity (provider = google-beta, service = "dataflow.googleapis.com", depends_on the API) and make the job depends_on it.'))
        mw = str(attr(r.body, "max_workers", "")).strip('"')
        if not mw.isdigit() or int(mw) > 3:
            out.append(Finding("DATAFLOW-WORKERS", "FAIL", r.addr, "max_workers is missing or above 3, so cost is not bounded.", "Set max_workers = 2."))
    return out


def rule_dataplex(resources):
    out = []
    for r in _of(resources, "google_dataplex_asset"):
        spec = _first(r.body, "resource_spec")
        if not _REF.search(str(attr(spec, "name", ""))):
            out.append(Finding("DATAPLEX-ASSET-REF", "FAIL", r.addr, "The asset names its bucket by a typed string, so it can be created before the bucket.",
                               'Set resource_spec { name = "projects/${var.project_id}/buckets/${google_storage_bucket.<name>.name}" type = "STORAGE_BUCKET" }.'))
        elif "projects/_/" in str(attr(spec, "name", "")) or "var.project_id" not in str(attr(spec, "name", "")):
            out.append(Finding("DATAPLEX-ASSET-NAME", "FAIL", r.addr, "The asset bucket name does not start with the real project id; Dataplex rejects projects/_/buckets/...",
                               'Set resource_spec { name = "projects/${var.project_id}/buckets/${google_storage_bucket.<name>.name}" type = "STORAGE_BUCKET" }.'))
    for r in _of(resources, "google_dataplex_zone"):
        if not _REF.search(str(attr(r.body, "lake", ""))):
            out.append(Finding("DATAPLEX-LAKE-REF", "FAIL", r.addr, "The zone names its lake by a typed string.", "Set lake = google_dataplex_lake.<name>.name."))
    return out


def rule_analytics_hub(resources):
    out = []
    for r in _of(resources, "google_bigquery_analytics_hub_data_exchange") + _of(resources, "google_bigquery_analytics_hub_listing"):
        key = "data_exchange_id" if r.type.endswith("data_exchange") else "listing_id"
        if "-" in str(attr(r.body, key, "")).replace("${random_id.suffix.hex}", ""):
            out.append(Finding("AHUB-ID-CHARS", "FAIL", r.addr, f"{key} has a hyphen, which Analytics Hub rejects (letters, digits and underscores only).",
                               f"Use underscores, for example {key} = \"sales_${{random_id.suffix.hex}}\"."))
    for r in _of(resources, "google_bigquery_analytics_hub_listing"):
        src = _first(r.body, "bigquery_dataset")
        if not _REF.search(str(attr(src, "dataset", ""))):
            out.append(Finding("AHUB-DATASET-REF", "FAIL", r.addr, "The listing names its dataset by a typed string.", "Set bigquery_dataset { dataset = google_bigquery_dataset.<name>.id }."))
        if not _REF.search(str(attr(r.body, "data_exchange_id", ""))):
            out.append(Finding("AHUB-EXCHANGE-REF", "FAIL", r.addr, "The listing names its exchange by a typed string.",
                               "Set data_exchange_id = google_bigquery_analytics_hub_data_exchange.<name>.data_exchange_id."))
    return out


def rule_bigtable(resources):
    out = []
    for r in _of(resources, "google_bigtable_instance"):
        dp = str(attr(r.body, "deletion_protection", "")).strip('"').lower()
        if dp != "false" and "var.deletion_protection" not in dp:
            out.append(Finding("BT-DELETE-PROTECT", "FAIL", r.addr, "deletion_protection is not false, so delete cannot remove the instance.", "Set deletion_protection = var.deletion_protection (default false)."))
        for cl in blocks(r.body, "cluster"):
            zone = str(attr(cl, "zone", "")).strip('"')
            if not (zone.startswith("asia-south1-") or zone.startswith("asia-south2-") or zone.startswith("${var.region}-")):
                out.append(Finding("BT-ZONE", "FAIL", r.addr, "The cluster zone is missing or outside the allowed regions (the guard does not look inside nested blocks).",
                                   'Set zone = "${var.region}-b" inside the cluster block.'))
            nodes = str(attr(cl, "num_nodes", "1")).strip('"')
            if nodes.isdigit() and int(nodes) > 1:
                out.append(Finding("BT-NODES", "FAIL", r.addr, "More than one node: each SSD node costs about USD 470 a month.", "Use num_nodes = 1."))
            cid = str(attr(cl, "cluster_id", "")).replace("${random_id.suffix.hex}", "xxxx")
            if not 6 <= len(cid) <= 30:
                out.append(Finding("NAME-LENGTH", "FAIL", r.addr, "cluster_id must be 6 to 30 characters.", "Use something like bt-${random_id.suffix.hex}-c1."))
    return out


def rule_data_fusion(resources):
    out = []
    for r in _of(resources, "google_data_fusion_instance"):
        if str(attr(r.body, "type", "")).strip('"') != "DEVELOPER":
            out.append(Finding("FUSION-EDITION", "FAIL", r.addr, "Only the DEVELOPER edition is cheap enough (BASIC and ENTERPRISE cost several times more).", 'Set type = "DEVELOPER".'))
        if str(attr(r.body, "private_instance", "false")).strip('"').lower() == "true":
            out.append(Finding("FUSION-PRIVATE", "FAIL", r.addr, "A private Data Fusion instance needs VPC peering and a reserved range, and fails in this sandbox.", "Set private_instance = false and remove network_config."))
        if not any(i.type == "google_project_service_identity" and "datafusion" in str(attr(i.body, "service", "")) for i in resources):
            out.append(Finding("FUSION-AGENT", "FAIL", r.addr, "No Data Fusion service identity: in a project that never used Data Fusion the service agent does not exist yet, and creation fails with 'Gaia id not found'.",
                               'Add google_project_service_identity (provider = google-beta, service = "datafusion.googleapis.com", depends_on the API) and make the instance depends_on it.'))
    return out


def rule_composer(resources):
    out = []
    buckets = {r.name for r in _of(resources, "google_storage_bucket")}
    for r in _of(resources, "google_composer_environment"):
        cfg = _first(r.body, "config")
        sw = _first(cfg, "software_config")
        img = str(attr(sw, "image_version", "")).strip('"')
        if not re.match(r"^composer-3-airflow-\d+(\.\d+){0,2}(-build\.\d+)?$", img):
            out.append(Finding("COMPOSER-IMAGE", "FAIL", r.addr, "image_version is not a Composer 3 image (Composer 1 and 2 cost more and clean up less).",
                               'Set image_version = "composer-3-airflow-2.10.5".'))
        sc = _first(r.body, "storage_config")  # a block of the resource itself, next to config (not inside it)
        if not _REF.search(str(attr(sc, "bucket", ""))):
            out.append(Finding("COMPOSER-BUCKET", "FAIL", r.addr, "No storage_config bucket of this design, so Composer creates a DAG bucket that stays behind on delete.",
                               "Create a google_storage_bucket (force_destroy = true, STANDARD, same region) and add storage_config { bucket = google_storage_bucket.<name>.name } "
                               "directly inside the google_composer_environment resource, next to the config block, not inside config."))
        node = _first(cfg, "node_config")
        if not attr(node, "service_account"):
            out.append(Finding("COMPOSER-SA", "FAIL", r.addr, "No environment service account.", "Create a service account and set node_config { service_account = ... } with roles/composer.worker."))
        if str(attr(cfg, "environment_size", "")).strip('"') != "ENVIRONMENT_SIZE_SMALL":
            out.append(Finding("COMPOSER-SIZE", "FAIL", r.addr, "environment_size is not ENVIRONMENT_SIZE_SMALL.", 'Set environment_size = "ENVIRONMENT_SIZE_SMALL".'))
        roles = " ".join(str(attr(m.body, "role", "")) for m in _of(resources, "google_project_iam_member"))
        if "composer.worker" not in roles:
            out.append(Finding("COMPOSER-ROLE", "FAIL", r.addr, "The environment service account has no roles/composer.worker grant.",
                               "Add google_project_iam_member roles/composer.worker for it, and make the environment depend_on it."))
        if "ServiceAgentV2Ext" not in " ".join(str(attr(m.body, "role", "")) for m in _of(resources, "google_service_account_iam_member")):
            out.append(Finding("COMPOSER-AGENT", "FAIL", r.addr, "The Composer service agent is not allowed to use the environment service account.",
                               "Add google_service_account_iam_member on that account, role roles/composer.ServiceAgentV2Ext, member serviceAccount:service-<project number>@cloudcomposer-accounts.iam.gserviceaccount.com."))
    return out


def rule_subnet_iam(resources):
    """Subnet sharing (the Shared VPC pattern inside one project): each grant names its subnet and its service account by reference."""
    out = []
    for r in _of(resources, "google_compute_subnetwork_iam_member"):
        if not re.search(r"google_compute_subnetwork\.[a-z0-9_]+", str(attr(r.body, "subnetwork", ""))):
            out.append(Finding("SUBNET-IAM-REF", "FAIL", r.addr, "The grant names its subnet by a typed string, so it can run before the subnet exists.",
                               "Set subnetwork = google_compute_subnetwork.<name>.name (and region = var.region, project = var.project_id)."))
        if not re.search(r"google_service_account\.[a-z0-9_]+", str(attr(r.body, "member", ""))):
            out.append(Finding("SUBNET-IAM-MEMBER", "FAIL", r.addr, "The member is not a service account created in this design.",
                               'Set member = "serviceAccount:${google_service_account.<name>.email}".'))
        if not attr(r.body, "region"):
            out.append(Finding("SUBNET-IAM-REGION", "FAIL", r.addr, "No region is set, so Terraform cannot find the subnet.", "Set region = var.region."))
    return out


def rule_shared_vpc(resources):
    """A VM in the Shared VPC service project runs on a subnet of the host (sandbox) project. The subnet must be named by reference,
    the VM's own service account must hold the subnet grant, and the VM must wait for that grant."""
    out = []
    grants = _of(resources, "google_compute_subnetwork_iam_member")
    for r in _of(resources, "google_compute_instance"):
        if "service_project_id" not in str(attr(r.body, "project", "")):
            continue
        nis = blocks(r.body, "network_interface")
        subnet_ref = re.search(r"google_compute_subnetwork\.([a-z0-9_]+)", " ".join(str(attr(n, "subnetwork", "")) for n in nis))
        if not subnet_ref:
            out.append(Finding("SVPC-SUBNET", "FAIL", r.addr, "The VM in the service project does not name a subnet of the host network by reference.",
                               "Set network_interface { subnetwork = google_compute_subnetwork.<name>.self_link } (never network = and never a typed name)."))
            continue
        sa_ref = re.search(r"google_service_account\.([a-z0-9_]+)", " ".join(str(attr(sa, "email", "")) for sa in blocks(r.body, "service_account")))
        match = [g for g in grants if subnet_ref.group(1) in str(attr(g.body, "subnetwork", ""))
                 and sa_ref and sa_ref.group(1) in str(attr(g.body, "member", ""))]
        if not match:
            out.append(Finding("SVPC-GRANT", "FAIL", r.addr, "The VM's service account has no roles/compute.networkUser on the shared subnet.",
                               "Add google_compute_subnetwork_iam_member (project = var.project_id, region = var.region, subnetwork = the subnet name, "
                               "role = roles/compute.networkUser, member = the VM service account email)."))
        elif "google_compute_subnetwork_iam_member" not in json.dumps(r.body.get("depends_on", ""), default=str):
            out.append(Finding("SVPC-GRANT-ORDER", "FAIL", r.addr, "The VM does not wait for the subnet grant, so it can be created before it may use the subnet.",
                               "Add the google_compute_subnetwork_iam_member to the VM's depends_on."))
    for r in resources:
        if "service_project_id" in str(attr(r.body, "project", "")) and r.type not in (
                "google_compute_instance", "google_service_account", "google_project_service", "google_project_iam_member", "google_compute_disk"):
            out.append(Finding("SVPC-PROJECT", "FAIL", r.addr, f"{r.type} cannot be created in the service project.",
                               "Only VMs, disks, service accounts, IAM roles and APIs go in the service project; everything else goes in var.project_id."))
    return out


RULES: list[Rule] = [rule_gcp_only, rule_sql_private, rule_sql_peering, rule_open_cidr, rule_public_iam, rule_primitive_roles,
                     rule_sa_key, rule_bucket, rule_hardcoded_secret, rule_run_ingress, rule_cmek, rule_labels,
                     rule_hardcoded_project, rule_gke, rule_vm, rule_redis, rule_external_address, rule_dns_private,
                     rule_runs_as_own_sa, rule_firestore, rule_literal_iam_targets, rule_load_balancer, rule_spanner,
                     rule_function, rule_vpn, rule_filestore, rule_direct_vpc_egress, rule_instance_template, rule_forwarding_rule, rule_peering,
                     rule_ncc, rule_bq_subscription, rule_gke_pool, rule_name_limits, rule_api_order, rule_workflow,
                     rule_type_allowlist, rule_wif, rule_psc, rule_firewall_policy_order, rule_instance_schedule,
                     rule_snapshot_policy, rule_pubsub_schema, rule_audit_logging, rule_dns_peering,
                     rule_gcs_subscription, rule_dataproc, rule_dataflow, rule_dataplex, rule_analytics_hub, rule_bigtable, rule_data_fusion, rule_composer, rule_subnet_iam, rule_shared_vpc]


def quick_findings(directory: Path) -> list[dict]:
    """The built-in rules only (no Checkov), fast enough to run whenever a diagram is drawn."""
    resources, _ = load_resources(Path(directory))
    out: list[Finding] = []
    for rule in RULES:
        out.extend(rule(resources))
    req = Path(directory) / "REQUEST.txt"
    out.extend(rule_unique_names(resources, req.read_text(encoding="utf-8") if req.exists() else ""))
    return [f.to_dict() for f in out]


def review_directory(directory: Path) -> dict:
    resources, errors = load_resources(directory)
    findings: list[Finding] = list(check_docs(load_docs(directory)))
    for rule in RULES:
        findings.extend(rule(resources))
    req_file = Path(directory) / "REQUEST.txt"
    request = req_file.read_text(encoding="utf-8") if req_file.exists() else ""
    findings.extend(rule_unique_names(resources, request))
    from . import checkov  # local import: optional tool

    ck = checkov.run_checkov(directory)
    findings.extend(Finding(**f) for f in ck["findings"])
    fails = [f for f in findings if f.severity == "FAIL"]
    warns = [f for f in findings if f.severity == "WARN"]
    verdict = "FIX" if (fails or errors) else "PASS"
    return {
        "checkov": {k: ck.get(k) for k in ("available", "passed", "failed", "version", "error")},
        "verdict": verdict,
        "resources_checked": len(resources),
        "parse_errors": errors,
        "fail_count": len(fails),
        "warn_count": len(warns),
        "findings": [f.to_dict() for f in findings],
    }
