"""Observer tools: verify a deployment converged and write the audit record. Read-only."""
import json
from datetime import datetime, timezone
import re
from pathlib import Path

from agents.common import audit, config
from agents.deployer.tools import PLATFORM_PROJECT, platform_project, run_tf, sandbox_project

_RUN_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def check_deployment(run_id: str) -> dict:
    """Check that an applied run is healthy: resources exist in state and the plan shows no drift.

    Args:
        run_id: The run_id that was applied.

    Returns:
        dict with 'healthy' (bool), resource count by type, and 'drift' details.
    """
    if not _RUN_ID.match(run_id):
        return {"healthy": False, "error": "invalid run_id"}
    project = sandbox_project()
    run_dir = Path(config.OUTPUT_DIR) / run_id
    if not project or project in (platform_project(), PLATFORM_PROJECT):
        return {"healthy": False, "error": "sandbox project is not configured safely"}
    if not (run_dir / "APPLIED.json").exists():
        return {"healthy": False, "error": "run has not been applied"}
    try:
        state = run_tf(["show", "-json"], run_dir)
        if state.returncode != 0:
            return {"healthy": False, "error": "could not read state", "output": (state.stderr or "")[-1500:]}
        all_items = json.loads(state.stdout).get("values", {}).get("root_module", {}).get("resources", [])
        # Data sources (mode "data") are lookups, not created resources: leave them out of counts and checks.
        resources = [r for r in all_items if r.get("mode", "managed") == "managed"]
        by_type: dict[str, int] = {}
        wrong_project = [
            f"{r.get('address')} is in project '{r.get('values', {}).get('project')}'"
            for r in resources
            if r.get("values", {}).get("project") not in (None, project)
        ]
        for r in resources:
            by_type[r.get("type", "?")] = by_type.get(r.get("type", "?"), 0) + 1
        drift = run_tf(["plan", "-detailed-exitcode", "-input=false", "-no-color", "-var", f"project_id={project}"], run_dir)
    except FileNotFoundError:
        return {"healthy": False, "error": "terraform binary not found on PATH"}
    except Exception as exc:  # noqa: BLE001
        return {"healthy": False, "error": f"{type(exc).__name__}: {exc}"}
    converged = drift.returncode == 0
    healthy = converged and bool(resources) and not wrong_project
    try:  # the page reads this file for its Health and Drift tiles, so they never depend on how the agent words its report
        (run_dir / "OBSERVED.json").write_text(json.dumps({
            "healthy": healthy, "drift_detected": drift.returncode == 2, "plan_failed": drift.returncode == 1,
            "resources": len(resources), "at": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
    except OSError:
        pass
    return {
        "healthy": healthy,
        "wrong_project": wrong_project,
        "resources_in_state": len(resources),
        "by_type": by_type,
        "drift": {"detected": drift.returncode == 2, "plan_failed": drift.returncode == 1,
                  "output": "" if converged else (drift.stdout + drift.stderr)[-1500:]},
    }


def write_audit(run_id: str, outcome: str, notes: str = "") -> dict:
    """Write the final audit record for a run.

    Args:
        run_id: The run_id.
        outcome: Short outcome such as 'healthy' or 'drift' or 'failed'.
        notes: One or two sentences of context.

    Returns:
        The audit row that was written (local JSONL, and BigQuery if configured).
    """
    if not _RUN_ID.match(run_id):
        return {"error": "invalid run_id"}
    return audit.record("observed", run_id, outcome=outcome, notes=notes[:500])
