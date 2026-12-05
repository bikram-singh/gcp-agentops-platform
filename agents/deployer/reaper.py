"""Auto-delete of sandbox runs that stay deployed too long.

Deterministic code, not an agent: no LLM can trigger or change it. A run is destroyed once it has been live for
AGENTOPS_AUTO_DELETE_HOURS (default 0.5, that is 30 minutes, when hosted; off on a local machine). A person can add AGENTOPS_EXTEND_HOURS
(default 0.5) up to AGENTOPS_MAX_EXTENSIONS times (default 2) with the "Keep" button. Every step is audited.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agents.common import audit, config, hosting

from .teardown import destroy_run
from .tools import live_runs

MAX_ATTEMPTS = 6
# Minutes to wait after the 1st, 2nd, ... failed delete before trying again. Google often needs a few minutes before a
# dependent resource (a network, a private connection) can be removed, so retrying every 2 minutes is too soon.
RETRY_MINUTES = (2, 5, 10, 20, 30)


def reap_state(run_dir: Path) -> dict:
    """What the reaper knows about a run's failed deletes: attempts, next_try and gave_up."""
    return _read(run_dir / "REAP.json")


def _float(name: str, default: str) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


def auto_delete_hours() -> float:
    """0 means off. Defaults to on only when hosted, so a local run never deletes anything unasked."""
    return _float("AGENTOPS_AUTO_DELETE_HOURS", "0.5" if hosting.iap_audience() else "0")


def extend_hours() -> float:
    return _float("AGENTOPS_EXTEND_HOURS", "0.5")


def max_extensions() -> int:
    return int(_float("AGENTOPS_MAX_EXTENSIONS", "2"))


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def live_since(run_dir: Path) -> datetime | None:
    if (run_dir / "DESTROYED.json").exists():
        return None
    for marker, key in (("APPLIED.json", "applied_at"), ("APPLY_FAILED.json", "at"), ("APPLYING.json", "at")):
        if (run_dir / marker).exists():
            raw = _read(run_dir / marker).get(key)
            try:
                return datetime.fromisoformat(raw) if raw else None
            except ValueError:
                return None
    return None


def extensions(run_dir: Path) -> int:
    return int(_read(run_dir / "KEEP.json").get("extensions", 0))


def deadline(run_dir: Path) -> datetime | None:
    hours = auto_delete_hours()
    since = live_since(run_dir)
    if hours <= 0 or since is None:
        return None
    return since + timedelta(hours=hours) + timedelta(hours=extend_hours() * extensions(run_dir))


def extend(run_id: str) -> dict:
    run_dir = Path(config.OUTPUT_DIR) / run_id
    if live_since(run_dir) is None:
        return {"status": "refused", "reason": "This run is not deployed, so there is nothing to keep."}
    if auto_delete_hours() <= 0:
        return {"status": "refused", "reason": "Auto-delete is off."}
    used = extensions(run_dir)
    if used >= max_extensions():
        return {"status": "refused", "reason": f"Already kept {used} time(s); the limit is {max_extensions()}. Delete it when you are done."}
    (run_dir / "KEEP.json").write_text(json.dumps({"extensions": used + 1}), encoding="utf-8")
    audit.record("extended", run_id, extensions=used + 1, hours=extend_hours())
    return {"status": "ok", "extensions": used + 1, "deadline": deadline(run_dir).isoformat()}


def sweep(now: datetime | None = None, destroy=destroy_run, lock: threading.Lock | None = None) -> list[dict]:
    """Destroy every run that is past its deadline. Skips the cycle if another job holds the lock."""
    now = now or datetime.now(timezone.utc)
    done: list[dict] = []
    for run_id in live_runs():
        run_dir = Path(config.OUTPUT_DIR) / run_id
        due = deadline(run_dir)
        if due is None or due > now:
            continue
        reap = _read(run_dir / "REAP.json")
        if int(reap.get("attempts", 0)) >= MAX_ATTEMPTS:
            continue
        try:
            wait_until = datetime.fromisoformat(reap["next_try"]) if reap.get("next_try") else None
        except ValueError:
            wait_until = None
        if wait_until is not None and wait_until > now:
            continue
        if lock is not None and not lock.acquire(blocking=False):
            break  # a person's job is running; try again next cycle
        try:
            hosting.set_actor("auto-delete")
            audit.record("auto_delete_started", run_id, deadline=due.isoformat())
            res = destroy(run_id)
            if res.get("status") == "destroyed":
                audit.record("auto_deleted", run_id, hours=auto_delete_hours())
            else:
                attempts = int(reap.get("attempts", 0)) + 1
                gave_up = attempts >= MAX_ATTEMPTS
                pause = int(res.get("retry_minutes") or RETRY_MINUTES[min(attempts, len(RETRY_MINUTES)) - 1])
                state = {"attempts": attempts, "gave_up": gave_up,
                         "next_try": None if gave_up else (now + timedelta(minutes=pause)).isoformat(),
                         "reason": str(res.get("reason") or res.get("status"))[:200]}
                (run_dir / "REAP.json").write_text(json.dumps(state), encoding="utf-8")
                audit.record("auto_delete_failed", run_id, attempts=attempts, reason=state["reason"],
                             next_try_in_minutes=None if gave_up else pause)
                if gave_up:
                    audit.record("auto_delete_gave_up", run_id, attempts=attempts,
                                 note="delete it from the Delete resources tab and check the sandbox project")
            done.append({"run_id": run_id, **{k: res.get(k) for k in ("status",)}})
        finally:
            hosting.set_actor(None)
            if lock is not None:
                lock.release()
    return done


_started = False


def start(lock: threading.Lock, interval: int | None = None) -> bool:
    """Start the background loop once. Does nothing when auto-delete is off."""
    global _started
    if _started or auto_delete_hours() <= 0:
        return False
    _started = True
    wait = interval or int(_float("AGENTOPS_REAPER_SECONDS", "120"))

    def loop() -> None:
        while True:
            time.sleep(wait)
            try:
                sweep(lock=lock)
            except Exception as exc:  # noqa: BLE001
                sys.stderr.write(f"[reaper] {type(exc).__name__}: {exc}\n")

    threading.Thread(target=loop, daemon=True, name="auto-delete").start()
    return True
