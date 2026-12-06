"""Destroy an applied sandbox run. A HUMAN action only: used by scripts/teardown.py and the local UI.

It is deliberately not registered as an agent tool, so no agent can destroy anything.
"""
import re
from pathlib import Path

from agents.common import audit, config

from .tools import PLATFORM_PROJECT, platform_project, project_args, run_tf, sandbox_project


# Resources whose provider default is "protected": a destroy fails until the flag is false.
_PROTECTED_BY_DEFAULT = ("google_workflows_workflow", "google_spanner_database", "google_bigquery_table", "google_container_cluster",
                         "google_cloud_run_v2_service", "google_cloud_run_v2_job", "google_sql_database_instance")
_FLAG = re.compile(r"(deletion_protection(?:_enabled)?\s*=\s*)(true|var\.deletion_protection)")


def drop_protection(run_dir: Path) -> bool:
    """Turn every delete protection off in the run's Terraform. True when a file changed."""
    changed = False
    for tf in run_dir.glob("*.tf"):
        text = tf.read_text(encoding="utf-8")
        new = _FLAG.sub(r"\1false", text)
        for rtype in _PROTECTED_BY_DEFAULT:
            block = re.compile(r'(resource\s+"%s"\s+"[^"]+"\s*\{\n)((?:(?!\n\}).)*)' % rtype, re.S)
            new = block.sub(lambda m: m.group(0) if "deletion_protection" in m.group(2)
                            else m.group(1) + "  deletion_protection = false\n" + m.group(2), new)
        if new != text:
            tf.write_text(new, encoding="utf-8", newline="\n")
            changed = True
    return changed


def protected_addresses(run_dir: Path) -> list[str]:
    found = []
    for tf in run_dir.glob("*.tf"):
        for m in re.finditer(r'resource\s+"(%s)"\s+"([^"]+)"' % "|".join(_PROTECTED_BY_DEFAULT), tf.read_text(encoding="utf-8")):
            found.append(f"{m.group(1)}.{m.group(2)}")
    return found


def destroy_run(run_id: str) -> dict:
    project = sandbox_project()
    if not project or project in (platform_project(), PLATFORM_PROJECT):
        return {"status": "refused", "reason": "AGENTOPS_SANDBOX_PROJECT must be set and must not be the platform project."}
    run_dir = Path(config.OUTPUT_DIR) / run_id
    marker = next((m for m in ("APPLIED.json", "APPLY_FAILED.json", "APPLYING.json") if (run_dir / m).exists()), None)
    if marker is None:
        return {"status": "refused", "reason": f"Nothing to destroy: '{run_id}' was never applied."}
    result = run_tf(["destroy", "-auto-approve", "-input=false", "-no-color", *project_args(run_dir, project)], run_dir, timeout=3600)
    output = (result.stdout + result.stderr)[-3000:]
    if result.returncode != 0 and "deletion_protection" in output.lower().replace(" ", "_") and drop_protection(run_dir):
        # A protected resource blocked the destroy: switch the protection off, apply only that change, then destroy again.
        # The apply is limited to the protected resources still in the state, so nothing already destroyed is created again.
        base = ["-auto-approve", "-input=false", "-no-color", *project_args(run_dir, project)]
        listing = run_tf(["state", "list"], run_dir, timeout=300)
        present = listing.stdout.splitlines() if listing.returncode == 0 else []
        targets = [f"-target={a}" for a in protected_addresses(run_dir) if any(x == a or x.startswith(a + "[") for x in present)]
        step = run_tf(["apply", *targets, *base], run_dir, timeout=3600) if targets else None
        if step is None or step.returncode == 0:
            result = run_tf(["destroy", *base], run_dir, timeout=3600)
            output = (result.stdout + result.stderr)[-3000:]
        else:
            output = (step.stdout + step.stderr)[-3000:]
    if result.returncode != 0 and "google_dataflow_job" in output:
        # A Dataflow job that cannot even be read (for example its worker service account is already gone) blocks the whole destroy.
        # A Dataflow job is never deleted, only cancelled, and a job that cannot be read cannot be cancelled either, so it is taken
        # out of the state and the rest is destroyed. A finished or failed job costs nothing.
        listing = run_tf(["state", "list"], run_dir, timeout=300)
        jobs = [a for a in (listing.stdout.splitlines() if listing.returncode == 0 else []) if a.startswith("google_dataflow_job.")]
        if jobs:
            rm = run_tf(["state", "rm", *jobs], run_dir, timeout=300)
            audit.record("state_removed_dataflow_job", run_id, jobs=jobs, ok=rm.returncode == 0)
            if rm.returncode == 0:
                result = run_tf(["destroy", "-auto-approve", "-input=false", "-no-color", *project_args(run_dir, project)], run_dir, timeout=3600)
                output = (result.stdout + result.stderr)[-3000:]
    if result.returncode != 0:
        audit.record("destroy_failed", run_id, project=project)
        if "serverless-ipv4" in output or "resourceInUseByAnotherResource" in output:
            # Cloud Run releases the network address of Direct VPC egress up to two hours after the service is gone.
            # Everything that costs money is already deleted; only free network objects remain, and the delete is retried.
            return {"status": "error", "output": output, "retry_minutes": 30,
                    "reason": "Cloud Run is still releasing its network address (Google takes up to 2 hours). Everything that costs "
                              "money is already deleted; only the free VPC and subnet are left. Delete again later, it is also retried automatically."}
        return {"status": "error", "output": output,
                "reason": "Destroy FAILED. Check the sandbox project in the console so nothing keeps costing money."}
    (run_dir / marker).rename(run_dir / "DESTROYED.json")
    audit.record("destroyed", run_id, project=project)
    return {"status": "destroyed", "output": output}
