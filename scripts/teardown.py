"""Destroy a deployed sandbox run (human command, not an agent tool).  Usage: python -m scripts.teardown <run_id>"""
import sys
from pathlib import Path

from dotenv import load_dotenv

from agents.common import config
from agents.deployer.teardown import destroy_run
from agents.deployer.tools import PLATFORM_PROJECT, platform_project, sandbox_project


def main(run_id: str) -> int:
    load_dotenv()
    project = sandbox_project()
    if not project or project in (platform_project(), PLATFORM_PROJECT):
        print("Refusing: AGENTOPS_SANDBOX_PROJECT must be set and must not be the platform project.")
        return 1
    if not any((Path(config.OUTPUT_DIR) / run_id / m).exists() for m in ("APPLIED.json", "APPLY_FAILED.json")):
        print(f"Nothing to destroy: '{run_id}' was never applied.")
        return 1
    print(f"This DESTROYS every resource created by run '{run_id}' in project '{project}'.")
    if input(f"Type the run id ({run_id}) to confirm: ").strip() != run_id:
        print("Cancelled.")
        return 1
    result = destroy_run(run_id)
    print(result.get("output", ""))
    if result["status"] != "destroyed":
        print(result.get("reason", "Destroy failed."))
        return 1
    print("Destroyed.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m scripts.teardown <run_id>")
    sys.exit(main(sys.argv[1]))
