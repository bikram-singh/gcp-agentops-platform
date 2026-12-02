"""Destroy an applied sandbox run. A HUMAN action only: used by scripts/teardown.py and the local UI.

It is deliberately not registered as an agent tool, so no agent can destroy anything.
"""
from pathlib import Path

from agents.common import audit, config

from .tools import PLATFORM_PROJECT, run_tf, sandbox_project


def destroy_run(run_id: str) -> dict:
    project = sandbox_project()
    if not project or project == PLATFORM_PROJECT:
        return {"status": "refused", "reason": "AGENTOPS_SANDBOX_PROJECT must be set and must not be the platform project."}
    run_dir = Path(config.OUTPUT_DIR) / run_id
    marker = next((m for m in ("APPLIED.json", "APPLY_FAILED.json") if (run_dir / m).exists()), None)
    if marker is None:
        return {"status": "refused", "reason": f"Nothing to destroy: '{run_id}' was never applied."}
    result = run_tf(["destroy", "-auto-approve", "-input=false", "-no-color", "-var", f"project_id={project}"], run_dir, timeout=1800)
    output = (result.stdout + result.stderr)[-3000:]
    if result.returncode != 0:
        audit.record("destroy_failed", run_id, project=project)
        return {"status": "error", "output": output,
                "reason": "Destroy FAILED. Check the sandbox project in the console so nothing keeps costing money."}
    (run_dir / marker).rename(run_dir / "DESTROYED.json")
    audit.record("destroyed", run_id, project=project)
    return {"status": "destroyed", "output": output}
