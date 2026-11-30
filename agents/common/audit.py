"""Append-only audit trail. Always writes a local JSONL line; also inserts into BigQuery when
AGENTOPS_AUDIT_TABLE=project.dataset.table is set (BigQuery path needs google-cloud-bigquery).
Never raises: auditing must not break a run."""
import getpass
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from agents.common import config


def record(event: str, run_id: str, **details) -> dict:
    row = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "run_id": run_id,
        "actor": getpass.getuser(),
        "details": json.dumps(details, default=str),
    }
    try:
        path = Path(config.OUTPUT_DIR) / "audit.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row) + "\n")
    except OSError as exc:
        row["local_error"] = str(exc)
    table = os.getenv("AGENTOPS_AUDIT_TABLE")
    if table:
        try:
            from google.cloud import bigquery  # optional dependency

            errors = bigquery.Client().insert_rows_json(table, [row])
            if errors:
                row["bq_error"] = str(errors)[:300]
        except Exception as exc:  # noqa: BLE001
            row["bq_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    if "bq_error" in row or "local_error" in row:
        sys.stderr.write(f"[audit warning] {row.get('bq_error') or row.get('local_error')}\n")
    return row
