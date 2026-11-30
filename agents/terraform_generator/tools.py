"""Tools for the Terraform generator. Plain typed functions, no cloud credentials needed.

Safety: files are only written under OUTPUT_DIR/<run_id>/, only .tf/.tfvars/.md names,
no path separators or '..'. Terraform is only ever run with fmt/init -backend=false/validate.
Never apply or destroy here - that belongs to the Deployer flow.
"""
import re
import shutil
import subprocess
from pathlib import Path

from agents.common.config import OUTPUT_DIR

_ALLOWED_SUFFIXES = (".tf", ".tfvars", ".md")
_RUN_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _run_dir(run_id: str) -> Path:
    if not _RUN_ID.match(run_id):
        raise ValueError("run_id must be 1-64 chars of letters, digits, '-' or '_'")
    return Path(OUTPUT_DIR) / run_id


def write_terraform_files(run_id: str, files: dict[str, str]) -> dict:
    """Write generated Terraform files to disk for a run.

    Args:
        run_id: Short identifier for this request, e.g. 'private-gke-demo'.
        files: Mapping of file name to file content, e.g. {'main.tf': '...', 'variables.tf': '...'}.
            Only .tf, .tfvars and .md names without folders are accepted.

    Returns:
        dict with 'status' ('ok' or 'error'), 'directory' and 'written' (list of names).
    """
    try:
        target = _run_dir(run_id)
    except ValueError as exc:
        return {"status": "error", "error": str(exc)}
    written = []
    for name, content in files.items():
        if "/" in name or "\\" in name or ".." in name or not name.endswith(_ALLOWED_SUFFIXES):
            return {"status": "error", "error": f"File name not allowed: {name!r}"}
    target.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (target / name).write_text(content, encoding="utf-8", newline="\n")
        written.append(name)
    return {"status": "ok", "directory": str(target), "written": sorted(written)}


def _tf(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["terraform", *args], cwd=cwd, capture_output=True, text=True, timeout=300)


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
    return {"status": status, "output": (val.stdout + val.stderr)[-4000:]}
