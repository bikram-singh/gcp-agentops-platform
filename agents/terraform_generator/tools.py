"""Tools for the Terraform generator. Plain typed functions, no cloud credentials needed.

Safety: files are only written under OUTPUT_DIR/<run_id>/, only .tf/.tfvars/.md names,
no path separators or '..'. Terraform is only ever run with fmt/init -backend=false/validate.
Never apply or destroy here - that belongs to the Deployer flow.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

from google.adk.tools import ToolContext

from agents.common import hosting
from agents.common.config import OUTPUT_DIR

_ALLOWED_SUFFIXES = (".tf", ".tfvars", ".md")
_RUN_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _run_dir(run_id: str) -> Path:
    if not _RUN_ID.match(run_id):
        raise ValueError("run_id must be 1-64 chars of letters, digits, '-' or '_'")
    return Path(OUTPUT_DIR) / run_id


def _session_id(tool_context) -> str:
    try:
        return str(tool_context.session.id)
    except Exception:  # noqa: BLE001 - called directly (tests, scripts): no session, no ownership check
        return ""


OWNER_FILE = "DESIGN_OWNER.txt"


def write_terraform_files(run_id: str, files: dict[str, str], tool_context: ToolContext = None) -> dict:
    """Write generated Terraform files to disk for a run.

    Args:
        run_id: Short identifier for this request, e.g. 'private-gke-demo'.
        files: Mapping of file name to file content, e.g. {'main.tf': '...', 'variables.tf': '...'}.
            Only .tf, .tfvars and .md names without folders are accepted.

    Returns:
        dict with 'status' ('ok' or 'error'), 'directory' and 'written' (list of names).
    """
    if str(run_id).strip().upper().startswith("OUT_OF_SCOPE"):
        return {"status": "error", "error": "OUT_OF_SCOPE is not a run_id. If the design has resources, choose a short descriptive "
                "run_id such as 'monitoring-uptime' and write the files; if it has none, write nothing and reply OUT_OF_SCOPE: <reason>."}
    try:
        target = _run_dir(run_id)
    except ValueError as exc:
        return {"status": "error", "error": str(exc)}
    written = []
    for name, content in files.items():
        if "/" in name or "\\" in name or ".." in name or not name.endswith(_ALLOWED_SUFFIXES):
            return {"status": "error", "error": f"File name not allowed: {name!r}"}
    used = [m for m in ("APPLIED.json", "APPLY_FAILED.json", "DESTROYED.json") if (target / m).exists()]
    if used:
        return {"status": "error", "error": f"run_id {run_id!r} was already deployed (or a deploy was attempted), so its "
                f"Terraform state is tied to the old files. Use a new run_id, for example {run_id + '-2'!r}."}
    owner = _session_id(tool_context)
    if owner and target.is_dir() and any(target.glob("*.tf")):
        marker = target / OWNER_FILE
        mine = marker.is_file() and marker.read_text(encoding="utf-8").strip() == owner
        if not mine:  # another design (maybe another person's) already holds this run id: never overwrite it
            return {"status": "error", "error": f"run_id {run_id!r} is already used by another design that has not been "
                    f"deployed. Use a new run_id, for example {run_id + '-2'!r}."}
    target.mkdir(parents=True, exist_ok=True)
    # A redesign replaces the whole run: drop old files and any earlier plan or approval so nothing stale is mixed in.
    for old in list(target.glob("*.tf")) + [target / n for n in ("tfplan", "plan_summary.json", "APPROVAL.json")]:
        if old.is_file() and old.name not in files:
            old.unlink()
    for name, content in files.items():
        (target / name).write_text(content, encoding="utf-8", newline="\n")
        written.append(name)
    if owner:
        (target / OWNER_FILE).write_text(owner, encoding="utf-8")
    return {"status": "ok", "directory": str(target), "written": sorted(written)}


def check_cloud_run_scaling(directory: Path) -> list[str]:
    """Every google_cloud_run_v2_service must have lifecycle { ignore_changes = [scaling] }.

    Cloud Run fills in service-level scaling defaults after apply; without this the plan shows
    permanent false drift. template[0].scaling is NOT the same attribute and does not fix it.
    """
    import hcl2  # local import: only needed here

    problems: list[str] = []
    for tf in sorted(directory.glob("*.tf")):
        try:
            data = hcl2.loads(tf.read_text(encoding="utf-8"))
        except Exception:
            continue  # syntax errors are reported by terraform validate
        for block in data.get("resource", []):
            for rtype, named in block.items():
                if rtype.strip('"') != "google_cloud_run_v2_service":
                    continue
                for name, body in named.items():
                    ignored: list[str] = []
                    for lc in body.get("lifecycle", []) or []:
                        for item in lc.get("ignore_changes", []) or []:
                            ignored.append(str(item).strip('"').strip())
                    if "scaling" not in ignored:
                        problems.append(
                            f"{tf.name}: google_cloud_run_v2_service.{name.strip(chr(34))} must contain "
                            "lifecycle { ignore_changes = [scaling] } (exactly `scaling`, not template[0].scaling)"
                        )
    return problems


def _tf(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, **hosting.tf_env(cwd)}
    return hosting.run_terraform(args, cwd, env, 300)


def validate_terraform(run_id: str) -> dict:
    """Run terraform fmt, init (no backend) and validate on a run's files. Never applies anything.

    Args:
        run_id: The same run_id used in write_terraform_files.

    Returns:
        dict with 'status' ('ok', 'invalid', 'error' or 'skipped') and 'output' text to fix issues.
    """
    try:
        target = _run_dir(run_id)
    except ValueError as exc:
        return {"status": "error", "output": str(exc)}
    if not target.is_dir():
        return {"status": "error", "output": f"No files found for run_id {run_id!r}"}
    if shutil.which("terraform") is None:
        return {"status": "skipped", "output": "terraform binary not found on PATH"}
    _tf(["fmt"], target)
    init = _tf(["init", "-backend=false", "-input=false", "-no-color"], target)
    if init.returncode != 0:
        return {"status": "invalid", "output": (init.stdout + init.stderr)[-4000:]}
    val = _tf(["validate", "-no-color"], target)
    status = "ok" if val.returncode == 0 else "invalid"
    output = (val.stdout + val.stderr)[-4000:]
    problems = check_cloud_run_scaling(target)
    if problems:
        status = "invalid"
        output = "Policy check failed:\n" + "\n".join(problems) + "\n" + output
    return {"status": status, "output": output}
