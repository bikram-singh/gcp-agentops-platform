"""Human approval of a planned deployment.  Usage:  python -m scripts.approve <run_id>
Only this command can create APPROVAL.json; the agents have no tool for it."""
import sys
from pathlib import Path

from dotenv import load_dotenv

from agents.common import audit, config
from agents.deployer.approval import load_summary, write_approval


def main(run_id: str) -> int:
    load_dotenv()
    run_dir = Path(config.OUTPUT_DIR) / run_id
    summary = load_summary(run_dir) if run_dir.is_dir() else None
    if summary is None:
        print(f"No plan found for '{run_id}'. Run the pipeline first (python -m scripts.run_local ...).")
        return 1
    print(f"\nRun:      {run_id}\nProject:  {summary['project']}\nPlanned:  {summary['planned_at']}")
    res, cost = summary["resources"], summary["cost"]
    print(f"Creates:  {res['total']} resources")
    for rtype, n in sorted(res["by_type"].items()):
        print(f"            {n} x {rtype}")
    print(f"Cost:     indicative USD {cost['low']:g}-{cost['high']:g} per month (cap {cost['cap']:g})")
    if not summary["guard_passed"]:
        print("\nThe plan did not pass the guard:")
        for v in summary["violations"]:
            print(f"  - {v}")
        return 1
    print("\nThis allows the Deployer to create these resources and bill them to the project above.")
    if input(f"Type the run id ({run_id}) to approve, anything else to cancel: ").strip() != run_id:
        print("Cancelled. Nothing approved.")
        return 1
    ok, msg = write_approval(run_dir)
    print(("Approved. Next: python -m scripts.deploy_local " + run_id) if ok else f"Not approved: {msg}")
    if ok:
        audit.record("approved", run_id, project=summary["project"])
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m scripts.approve <run_id>")
    sys.exit(main(sys.argv[1]))
