"""Security reviewer tool. Reads generated Terraform; never modifies files."""
import re
from pathlib import Path

from google.adk.tools import ToolContext

from agents.common import config

from .rules import review_directory

_RUN_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def review_terraform(run_id: str, tool_context: ToolContext) -> dict:
    """Run the deterministic security rules on a run's Terraform files.

    Args:
        run_id: The run_id of the generated Terraform (same as used by the generator).

    Returns:
        dict with 'verdict' ('PASS' or 'FIX'), counts, and 'findings' (rule, severity, resource,
        message, fix). A PASS also ends the generate-and-review loop.
    """
    if not _RUN_ID.match(run_id):
        return {"verdict": "FIX", "error": "invalid run_id", "findings": []}
    directory = Path(config.OUTPUT_DIR) / run_id
    if not directory.is_dir():
        return {"verdict": "FIX", "error": f"no files for run_id {run_id!r}", "findings": []}
    result = review_directory(directory)
    if result["verdict"] == "PASS":
        tool_context.actions.escalate = True  # exit the LoopAgent
    return result
