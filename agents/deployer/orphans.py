"""Find sandbox resources that carry an AgentOps run label but belong to no live run (leftovers).

Every deployed resource gets the label agentops-run=<run id> (see labels.py). Once a run is deleted nothing with that label
should remain. This lists what does, using Cloud Asset Inventory, and records the result. It only reports: it never deletes,
because a leftover can be the only trace of a failed delete and a person should decide.

Asset Inventory lags a few minutes behind real changes, so anything touched in the last 20 minutes is ignored, and a scan
that cannot run (API off, no permission) says so instead of claiming the project is clean.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agents.common import audit, config

from .labels import LABEL_KEY
from .tools import live_runs, sandbox_project, service_project

URL = "https://cloudasset.googleapis.com/v1/projects/{p}:searchAllResources"
GRACE = timedelta(minutes=20)
# Cloud KMS keys and key rings can never be deleted (Google only lets their versions be destroyed), so they are not leftovers.
NOT_DELETABLE = {"cloudkms.googleapis.com/CryptoKey", "cloudkms.googleapis.com/KeyRing", "cloudkms.googleapis.com/CryptoKeyVersion"}


def _file() -> Path:
    return Path(config.OUTPUT_DIR) / "orphans.json"


def _session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return AuthorizedSession(creds)


def _parse_time(v: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None
    except ValueError:
        return None


def find_orphans(project: str, live: set[str], now: datetime | None = None, session=None) -> dict:
    """{'status': 'ok'|'unavailable', 'orphans': [...], 'checked': int, 'reason'?: str}"""
    now = now or datetime.now(timezone.utc)
    try:
        session = session or _session()
    except Exception as exc:  # noqa: BLE001
        return {"status": "unavailable", "reason": f"no credentials: {type(exc).__name__}", "orphans": [], "checked": 0}
    live_labels = {r.lower()[:63] for r in live}
    found, seen, token = [], 0, None
    for _ in range(20):  # at most 20 pages of 500
        params = {"query": f"labels.{LABEL_KEY}:*", "pageSize": 500}
        if token:
            params["pageToken"] = token
        try:
            resp = session.get(URL.format(p=project), params=params, timeout=30)
        except Exception as exc:  # noqa: BLE001
            return {"status": "unavailable", "reason": f"{type(exc).__name__}", "orphans": [], "checked": seen}
        if resp.status_code != 200:
            return {"status": "unavailable", "reason": f"Cloud Asset API answered {resp.status_code}", "orphans": [],
                    "checked": seen}
        body = resp.json()
        for item in body.get("results", []):
            seen += 1
            run = (item.get("labels") or {}).get(LABEL_KEY)
            if item.get("assetType") in NOT_DELETABLE:
                continue
            if not run or run in live_labels:
                continue
            changed = _parse_time(item.get("updateTime")) or _parse_time(item.get("createTime"))
            if changed and now - changed < GRACE:
                continue
            found.append({"run": run, "type": str(item.get("assetType", "")).split("/")[-1],
                          "name": str(item.get("name", "")).rsplit("/", 1)[-1], "location": item.get("location"),
                          "since": changed.isoformat() if changed else None})
        token = body.get("nextPageToken")
        if not token:
            break
    return {"status": "ok", "orphans": found, "checked": seen}


def scan(find=find_orphans) -> dict:
    project = sandbox_project()
    if not project:
        res = {"status": "unavailable", "reason": "no sandbox project is set", "orphans": [], "checked": 0}
    else:
        live = set(live_runs())
        res = find(project, live)
        sp = service_project()
        if sp and res.get("status") == "ok":  # the Shared VPC service project is scanned too
            more = find(sp, live)
            if more.get("status") == "ok":
                res["orphans"] = res["orphans"] + more["orphans"]
                res["checked"] = res.get("checked", 0) + more.get("checked", 0)
            else:
                res = {"status": "unavailable", "reason": "service project: " + str(more.get("reason")), "orphans": res["orphans"], "checked": res.get("checked", 0)}
    res["checked_at"] = datetime.now(timezone.utc).isoformat()
    try:
        _file().parent.mkdir(parents=True, exist_ok=True)
        _file().write_text(json.dumps(res), encoding="utf-8")
    except OSError:
        pass
    audit.record("orphan_scan", "-", status=res["status"], found=len(res["orphans"]), checked=res.get("checked", 0),
                 reason=res.get("reason"))
    return res


def last_scan() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "never", "orphans": []}


def _hours() -> float:
    try:
        return float(os.getenv("AGENTOPS_ORPHAN_SCAN_HOURS", "24"))
    except ValueError:
        return 24.0


_started = False


def start(lock: threading.Lock) -> bool:
    """Nightly scan in the background (first one 10 minutes after start). 0 hours turns it off."""
    global _started
    if _started or _hours() <= 0:
        return False
    _started = True

    def loop() -> None:
        time.sleep(600)
        while True:
            if lock.acquire(blocking=False):  # never scan in the middle of a deploy or delete
                try:
                    scan()
                except Exception as exc:  # noqa: BLE001
                    sys.stderr.write(f"[orphans] {type(exc).__name__}: {exc}\n")
                finally:
                    lock.release()
            time.sleep(_hours() * 3600)

    threading.Thread(target=loop, daemon=True, name="orphan-scan").start()
    return True
