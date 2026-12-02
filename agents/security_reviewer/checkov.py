"""Optional second opinion from Checkov (free, open source, Apache-2.0, runs offline).

Our own rules stay the deciding gate. Checkov adds hundreds of community checks: every finding is reported, and only
the ids listed under `block` in policies/checkov.yaml can stop a design. If Checkov is not installed the review runs
without it and says so, so nothing breaks.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import yaml

POLICY = Path(__file__).resolve().parents[2] / "policies" / "checkov.yaml"
TIMEOUT = 120


def find_checkov() -> str | None:
    for candidate in (os.getenv("AGENTOPS_CHECKOV", ""), "/opt/checkov/bin/checkov", shutil.which("checkov") or ""):
        if candidate and Path(candidate).exists():
            return candidate
    return None


def policy() -> dict:
    data = yaml.safe_load(POLICY.read_text(encoding="utf-8")) or {}
    return {"block": set(data.get("block") or []), "skip": list(data.get("skip") or [])}


def run_checkov(directory: Path) -> dict:
    """Returns {"available": bool, "findings": [...], "passed": n, "failed": n, "version": str, "error": str|None}."""
    exe = find_checkov()
    if exe is None:
        return {"available": False, "findings": []}
    pol = policy()
    cmd = [exe, "-d", str(directory), "--framework", "terraform", "--skip-download", "--compact", "--quiet",
           "-o", "json", "--skip-path", r"\.terraform"]
    if pol["skip"]:
        cmd += ["--skip-check", ",".join(pol["skip"])]
    env = {**os.environ, "BC_SKIP_MAPPING": "TRUE", "CHECKOV_RUN_SCA_PACKAGE_SCAN_V2": "false"}
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT, env=env)
        data = json.loads(cp.stdout)
    except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
        return {"available": True, "findings": [], "error": f"{type(exc).__name__}: {str(exc)[:150]}"}
    if isinstance(data, list):
        data = data[0] if data else {}
    summary = data.get("summary", {})
    findings = []
    for f in (data.get("results") or {}).get("failed_checks", []):
        cid = f.get("check_id", "?")
        findings.append({
            "rule": f"checkov:{cid}",
            "severity": "FAIL" if cid in pol["block"] else "WARN",
            "resource": f.get("resource", "?"),
            "message": f.get("check_name", ""),
            "fix": f"See Checkov check {cid}" + (f" ({f['guideline']})" if f.get("guideline") else ""),
        })
    return {"available": True, "findings": findings, "passed": summary.get("passed"), "failed": summary.get("failed"),
            "version": summary.get("checkov_version"), "error": None}
