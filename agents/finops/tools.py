"""FinOps tool: indicative monthly cost from the generated Terraform. Read-only."""
import os
import re
from pathlib import Path

import yaml

from agents.common import config
from agents.security_reviewer.rules import _clean, attr, blocks, load_docs, load_resources

from . import pricing

ASSUMPTIONS = Path(__file__).resolve().parents[2] / "policies" / "cost_assumptions.yaml"
_RUN_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _load_assumptions() -> dict:
    return yaml.safe_load(ASSUMPTIONS.read_text(encoding="utf-8"))


def design_region(directory: Path) -> str:
    """The region the design deploys to: the default of the Terraform variable "region", else AGENTOPS_REGION, else Mumbai."""
    for _name, doc in load_docs(directory):
        for var in doc.get("variable", []) or []:
            spec = next((v for k, v in var.items() if _clean(k) == "region"), None) if isinstance(var, dict) else None
            default = _clean(spec.get("default")) if isinstance(spec, dict) else None
            if isinstance(default, str) and default and not default.startswith("${"):
                return default
    return os.getenv("AGENTOPS_REGION", "asia-south1")


def _estimate(run_id: str, live_pricing: bool = True) -> dict:
    """Estimate indicative monthly cost (USD range) for a run's Terraform and flag cost drivers.

    Args:
        run_id: The run_id of the generated Terraform.

    Returns:
        dict with total_low, total_high, items, unpriced types, always_on resources, suggestions
        and a disclaimer. Figures are assumptions, not live prices.
    """
    if not _RUN_ID.match(run_id):
        return {"error": "invalid run_id"}
    directory = Path(config.OUTPUT_DIR) / run_id
    if not directory.is_dir():
        return {"error": f"no files for run_id {run_id!r}"}
    assumptions = _load_assumptions()
    priced, free = assumptions["resources"], set(assumptions["free_types"])
    tiers = assumptions.get("sql_tier_ranges", {})
    resources, errors = load_resources(directory)
    region = design_region(directory)
    items, unpriced, always_on, suggestions = [], [], [], []
    total_low = total_high = 0.0
    for r in resources:
        if r.type in free:
            continue
        if r.type == "google_compute_global_forwarding_rule" and str(attr(r.body, "target", "")).strip('"') in ("all-apis", "vpc-sc"):
            continue  # a Private Service Connect endpoint for Google APIs has no hourly charge (traffic is billed per GB)
        spec = priced.get(r.type)
        if spec is None:
            unpriced.append(r.addr)
            continue
        low, high, note = spec["low"], spec["high"], spec["note"]
        if r.type == "google_sql_database_instance":
            tier = next((attr(s, "tier") for s in blocks(r.body, "settings") if attr(s, "tier")), None)
            if tier in tiers:
                low, high = tiers[tier]
                note = f"tier {tier}"
            elif tier:
                note = f"tier {tier} (not in assumptions table, using generic range)"
        source = "estimate"
        live = spec.get("live")
        if live and live_pricing and os.getenv("AGENTOPS_LIVE_PRICING", "true").lower() != "false":
            found = pricing.live_price(live, region)
            if found:
                low, high, note = pricing.monthly_range(live, found)
                source = "live"
        items.append({"resource": r.addr, "low": low, "high": high, "note": note, "source": source})
        total_low += low
        total_high += high
        if spec.get("always_on"):
            always_on.append(r.addr)
        if r.type == "google_vpc_access_connector":
            suggestions.append("Consider Direct VPC egress for Cloud Run instead of a VPC connector (no connector instances to pay for).")
        if r.type == "google_compute_router_nat":
            suggestions.append("Cloud NAT is billed per gateway; remove it if workloads only need Private Google Access.")
    return {
        "total_low": round(total_low, 2),
        "total_high": round(total_high, 2),
        "currency": "USD per month (indicative)",
        "items": items,
        "unpriced": unpriced,
        "always_on": always_on,
        "suggestions": sorted(set(suggestions)),
        "parse_errors": errors,
        "priced_for_region": region,
        "live_priced": sum(1 for i in items if i["source"] == "live"),
        "disclaimer": assumptions["disclaimer"],
    }


def estimate_cost(run_id: str) -> dict:
    """Estimate indicative monthly cost (USD range) for a run's Terraform and flag cost drivers.

    Args:
        run_id: The run_id of the generated Terraform.

    Returns:
        dict with total_low, total_high, items, unpriced types, always_on resources, suggestions
        and a disclaimer. Figures are assumptions, not live prices.
    """
    return _estimate(run_id, True)
