"""Plan guard: decides whether a Terraform plan is allowed to be deployed to the sandbox.

Pure functions (no I/O) so they are easy to test. The plan comes from `terraform show -json`.
"""
from __future__ import annotations

ALLOWED_TYPES = {
    "google_project_service",
    "google_compute_network", "google_compute_subnetwork", "google_compute_global_address",
    "google_service_networking_connection", "google_vpc_access_connector", "google_compute_firewall",
    "google_sql_database_instance", "google_sql_database", "google_sql_user",
    "google_cloud_run_v2_service", "google_cloud_run_v2_service_iam_member",
    "google_secret_manager_secret", "google_secret_manager_secret_version",
    "google_secret_manager_secret_iam_member",
    "google_kms_key_ring", "google_kms_crypto_key", "google_kms_crypto_key_iam_member",
    "google_service_account", "google_project_iam_member",
    "google_storage_bucket", "google_pubsub_topic", "google_pubsub_subscription",
    "random_password", "random_id",
}
PRIMITIVE_ROLES = {"roles/owner", "roles/editor"}


def _config_refs(plan: dict, address: str, attribute: str) -> list[str]:
    """References used by a resource attribute in the configuration (for values unknown until apply)."""
    stack = [plan.get("configuration", {}).get("root_module", {})]
    while stack:
        mod = stack.pop()
        for res in mod.get("resources", []):
            if res.get("address") == address:
                return res.get("expressions", {}).get(attribute, {}).get("references", []) or []
        stack.extend(c.get("module", {}) for c in mod.get("module_calls", {}).values())
    return []


def evaluate_plan(plan: dict, cost_high: float, max_monthly_usd: float, project: str | None = None) -> list[str]:
    """Return a list of violations (empty list means the plan may be deployed after human approval)."""
    violations: list[str] = []
    for rc in plan.get("resource_changes", []):
        change = rc.get("change", {})
        actions = change.get("actions", [])
        if actions == ["no-op"]:
            continue
        addr, rtype = rc.get("address", "?"), rc.get("type", "?")
        after = change.get("after") or {}
        if rtype not in ALLOWED_TYPES:
            violations.append(f"{addr}: resource type '{rtype}' is not on the deploy allowlist")
        if project and after.get("project") not in (None, project):
            violations.append(f"{addr}: would be created in project '{after.get('project')}', not the sandbox '{project}'")
        if project and rtype not in {"random_password", "random_id"} and "project" in after and after.get("project") is None:
            violations.append(f"{addr}: project is not set in the plan, refusing (could land in the wrong project)")
        if actions != ["create"]:
            violations.append(f"{addr}: only 'create' is allowed for a sandbox deploy, plan says {actions}")
        if rtype == "google_project_iam_member":
            role, member = str(after.get("role", "")), after.get("member")
            if role in PRIMITIVE_ROLES:
                violations.append(f"{addr}: primitive role {role} is not allowed")
            if member is None:
                refs = _config_refs(plan, addr, "member")
                if not any(r.startswith("google_service_account.") for r in refs):
                    violations.append(f"{addr}: member must be a service account created in this plan")
            elif not str(member).startswith("serviceAccount:"):
                violations.append(f"{addr}: member must be a service account, got '{member}'")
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
        if actions == ["no-op"]:
            continue
        counts[rc.get("type", "?")] = counts.get(rc.get("type", "?"), 0) + 1
        changes.append({"address": rc.get("address"), "type": rc.get("type"), "actions": actions})
    return {"total": len(changes), "by_type": counts, "changes": changes}
