"""Live unit prices from the Cloud Billing Catalog API, with a safe fallback.

Used only for the resource types that name a `live:` mapping in policies/cost_assumptions.yaml. Any problem (API not
enabled, no network, SKU not found) returns None and the FinOps tool falls back to the assumption table, so the cost
estimate never breaks. Results are cached on disk for 24 hours. The catalog is free to call.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

from agents.common import config

API = "https://cloudbilling.googleapis.com/v1"
TTL = 24 * 3600
HOURS_PER_MONTH = 730


def _token() -> str:
    import google.auth
    from google.auth.transport.requests import Request

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(Request())
    return creds.token


def _get(path: str, params: dict | None = None, token: str | None = None) -> dict:
    url = f"{API}/{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token or _token()}"})
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 (fixed https host)
        return json.load(resp)


def _pages(path: str, key: str, params: dict) -> list[dict]:
    out, token, page = [], _token(), None
    for _ in range(40):
        data = _get(path, {**params, **({"pageToken": page} if page else {})}, token)
        out += data.get(key, [])
        page = data.get("nextPageToken")
        if not page:
            break
    return out


def service_id(display_name: str) -> str | None:
    for s in _pages("services", "services", {"pageSize": 5000}):
        if s.get("displayName") == display_name:
            return s["name"].split("/")[-1]
    return None


def _unit_price(sku: dict) -> tuple[float, str] | None:
    info = (sku.get("pricingInfo") or [{}])[0].get("pricingExpression", {})
    rates = info.get("tieredRates") or []
    if not rates:
        return None
    # the first tier (starts at 0) is the normal price; free tiers have a price of 0, so take the first non-zero
    for r in sorted(rates, key=lambda r: float(r.get("startUsageAmount", 0))):
        price = float(r["unitPrice"].get("units", 0) or 0) + float(r["unitPrice"].get("nanos", 0)) / 1e9
        if price > 0:
            return price, info.get("usageUnit", "")
    return None


def find_sku(service: str, pattern: str, region: str, fetch=_pages) -> dict | None:
    """Return {price, unit, description} for the first SKU in `region` (or global) matching the regex."""
    sid = service_id(service) if fetch is _pages else None
    path = f"services/{sid}/skus" if sid else None
    if fetch is _pages and not path:
        return None
    skus = fetch(path or "skus", "skus", {"currencyCode": "USD", "pageSize": 5000})
    rx = re.compile(pattern, re.I)
    for sku in skus:
        regions = sku.get("serviceRegions") or []
        if not rx.search(sku.get("description", "")):
            continue
        if regions and regions != [region] and regions != ["global"]:
            continue
        p = _unit_price(sku)
        if p:
            return {"price": p[0], "unit": p[1], "description": sku["description"]}
    return None


def _cache_path() -> Path:
    return Path(config.OUTPUT_DIR) / "pricing_cache.json"


def live_price(spec: dict, region: str, now: float | None = None, finder=find_sku) -> dict | None:
    """Cached live price for one mapping, or None. Never raises."""
    now = now or time.time()
    key = f"{spec['service']}|{spec['sku']}|{region}"
    cache: dict = {}
    try:
        cache = json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    hit = cache.get(key)
    if hit and now - hit["at"] < TTL:
        return hit["value"]
    try:
        value = finder(spec["service"], spec["sku"], region)
    except Exception:  # noqa: BLE001 - any failure means "use the assumption table"
        return hit["value"] if hit else None
    if value:
        cache[key] = {"at": now, "value": value}
        try:
            _cache_path().parent.mkdir(parents=True, exist_ok=True)
            _cache_path().write_text(json.dumps(cache), encoding="utf-8")
        except OSError:
            pass
    return value


def monthly_range(spec: dict, found: dict) -> tuple[float, float, str]:
    """Turn a unit price into a monthly low-high range using the quantities in the mapping."""
    per_hour = found["unit"].lower() in ("h", "hour")
    mult = HOURS_PER_MONTH if per_hour else 1
    lo, hi = spec.get("qty_low", 1), spec.get("qty_high", 1)
    price = found["price"] * mult
    return round(price * lo, 2), round(price * hi, 2), f"live price USD {found['price']:.4g}/{found['unit']} x {lo}-{hi} ({found['description']})"
