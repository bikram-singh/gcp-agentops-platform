"""Human approval, kept OUT of the agents' tools on purpose.

Only `python -m scripts.approve <run_id>` writes APPROVAL.json. It stores a fingerprint of the saved
plan plus the Terraform files; if anything changes afterwards, the approval no longer matches and the
Deployer refuses to apply.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from agents.common import hosting


def plan_fingerprint(run_dir: Path) -> str:
    h = hashlib.sha256()
    plan = run_dir / "tfplan"
    h.update(plan.read_bytes() if plan.exists() else b"")
    for tf in sorted(run_dir.glob("*.tf")):
        h.update(tf.name.encode())
        h.update(tf.read_bytes())
    return h.hexdigest()


def load_summary(run_dir: Path) -> dict | None:
    path = run_dir / "plan_summary.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def write_approval(run_dir: Path) -> tuple[bool, str]:
    summary = load_summary(run_dir)
    if summary is None:
        return False, "No plan_summary.json. Run the pipeline (planning step) first."
    if not summary.get("guard_passed"):
        return False, "The plan did not pass the guard, so it cannot be approved."
    if plan_fingerprint(run_dir) != summary.get("fingerprint"):
        return False, "Files or plan changed since planning. Re-run the planning step."
    approval = {
        "run_id": summary["run_id"],
        "project": summary["project"],
        "fingerprint": summary["fingerprint"],
        "approved_by": hosting.actor(),
        "approved_at": datetime.now(timezone.utc).isoformat(),
    }
    (run_dir / "APPROVAL.json").write_text(json.dumps(approval, indent=2), encoding="utf-8")
    return True, "approved"


def check_approval(run_dir: Path) -> tuple[bool, str]:
    summary = load_summary(run_dir)
    path = run_dir / "APPROVAL.json"
    if summary is None or not summary.get("guard_passed"):
        return False, "no valid plan summary"
    if not path.exists():
        return False, "not approved: run `python -m scripts.approve <run_id>` first"
    approval = json.loads(path.read_text(encoding="utf-8"))
    current = plan_fingerprint(run_dir)
    if approval.get("fingerprint") != current or summary.get("fingerprint") != current:
        return False, "approval is stale: the plan or Terraform files changed after approval"
    if approval.get("project") != summary.get("project"):
        return False, "approval is for a different project"
    return True, "ok"
