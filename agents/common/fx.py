"""Live USD to INR rate for showing prices in rupees.

The rate comes from the free Frankfurter API (no key). It is fetched at most every 12 hours and kept in memory and in a small
file next to the run data. If the service cannot be reached the last rate we saw is used and marked as such; if there never
was one, no rate is returned and the UI keeps showing dollars. Nothing here ever invents a rate.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import httpx

from agents.common import config

URL = "https://api.frankfurter.dev/v1/latest?base=USD&symbols=INR"
_TTL = 12 * 3600
_LOCK = threading.Lock()
_CACHE: dict = {}


def _file() -> Path:
    return Path(config.OUTPUT_DIR) / "fx.json"


def _read_file() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_file(data: dict) -> None:
    try:
        _file().parent.mkdir(parents=True, exist_ok=True)
        _file().write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def _fetch() -> dict | None:
    try:
        r = httpx.get(os.getenv("AGENTOPS_FX_URL", URL), timeout=6)
        r.raise_for_status()
        j = r.json()
        rate = float(j["rates"]["INR"])
        if rate <= 0:
            return None
        return {"rate": rate, "date": j.get("date"), "fetched": time.time()}
    except Exception:  # noqa: BLE001 - any failure means "use the last known rate"
        return None


def usd_inr(fetch=_fetch, now=time.time) -> dict:
    """{'rate': float|None, 'date': 'YYYY-MM-DD'|None, 'stale': bool}"""
    with _LOCK:
        cur = _CACHE or _read_file()
        if cur and now() - float(cur.get("fetched", 0)) < _TTL:
            _CACHE.update(cur)
            return {"rate": cur["rate"], "date": cur.get("date"), "stale": False}
        fresh = fetch()
        if fresh:
            _CACHE.clear()
            _CACHE.update(fresh)
            _write_file(fresh)
            return {"rate": fresh["rate"], "date": fresh.get("date"), "stale": False}
        if cur and cur.get("rate"):
            _CACHE.update(cur)
            return {"rate": cur["rate"], "date": cur.get("date"), "stale": True}
        return {"rate": None, "date": None, "stale": False}
