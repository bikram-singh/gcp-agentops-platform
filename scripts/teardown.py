"""Destroy a deployed sandbox run (human command, not an agent tool).  Usage: python -m scripts.teardown <run_id>"""
import sys
from pathlib import Path

from dotenv import load_dotenv

from agents.common import audit, config
from agents.deployer.tools import PLATFORM_PROJECT, run_tf, sandbox_project


def main(run_id: str) -> int:
    load_dotenv()
    project = sandbox_project()
    if not project or project == PLATFORM_PROJECT:
        print("Refusing: AGENTOPS_SANDBOX_PROJECT must be set and must not be the platform project.")
        return 1
    run_dir = Path(config.OUTPUT_DIR) / run_id
    if not (run_dir / "APPLIED.json").exists():
        print(f"Nothing to destroy: '{run_id}' was never applied.")
        return 1
    print(f"This DESTROYS every resource created by run '{run_id}' in project '{project}'.")
    if input(f"Type the run id ({run_id}) to confirm: ").strip() != run_id:
        print("Cancelled.")
        return 1
    result = run_tf(["destroy", "-auto-approve", "-input=false", "-no-color", "-var", f"project_id={project}"], run_dir, timeout=1800)
    print((result.stdout + result.stderr)[-3000:])
    if result.returncode != 0:
        audit.record("destroy_failed", run_id, project=project)
        print("Destroy FAILED. Check the sandbox project in the console so nothing keeps costing money.")
        return 1
    (run_dir / "APPLIED.json").rename(run_dir / "DESTROYED.json")
    audit.record("destroyed", run_id, project=project)
    print("Destroyed.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m scripts.teardown <run_id>")
    sys.exit(main(sys.argv[1]))
