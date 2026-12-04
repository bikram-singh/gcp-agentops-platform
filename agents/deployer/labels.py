"""Label every resource a run creates with agentops-run=<run id>.

Done with the Google provider's default_labels in a Terraform override file written at plan time, after the security review,
so the generator cannot forget or change it. Resources that do not support labels simply ignore it. The label is what the
orphan scan uses to tell which resources belong to which run.
"""
from __future__ import annotations

import re
from pathlib import Path

LABEL_KEY = "agentops-run"
FILE = "agentops_labels_override.tf"


def label_value(run_id: str) -> str:
    """Label values allow lowercase letters, digits, '-' and '_', at most 63 characters."""
    return re.sub(r"[^a-z0-9_-]", "-", run_id.lower())[:63]


def write_labels(run_dir: Path, run_id: str) -> None:
    body = (
        "# Written by the deployer. Do not edit: it labels every resource with the run that created it.\n"
        'provider "google" {\n'
        "  default_labels = {\n"
        f'    "{LABEL_KEY}" = "{label_value(run_id)}"\n'
        "  }\n"
        "}\n"
    )
    path = run_dir / FILE
    if not path.exists() or path.read_text(encoding="utf-8") != body:
        path.write_text(body, encoding="utf-8")
