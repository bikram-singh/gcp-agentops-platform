"""Check, before a plan can be approved, that every exact resource name in the plan is still free.

Names that depend on a random suffix are unknown until apply, so they never show up here. A name the person asked for is
known at plan time, and we look it up in the sandbox project with the Google APIs. If it is already taken the plan is blocked
with a clear message and nothing is created. A lookup that cannot be answered (API not enabled yet, no permission) is
skipped rather than treated as taken.
"""
from __future__ import annotations

from typing import Callable

# type -> (what to say, url builder(project, after, name))
_C = "https://compute.googleapis.com/compute/v1/projects/{p}"


def _zone(after: dict) -> str | None:
    z = after.get("zone")
    return z.rsplit("/", 1)[-1] if isinstance(z, str) else None


def _region(after: dict) -> str | None:
    r = after.get("region")
    if isinstance(r, str):
        return r.rsplit("/", 1)[-1]
    return None


def _loc(after: dict) -> str | None:
    v = after.get("location") or after.get("region") or after.get("zone")
    return v.rsplit("/", 1)[-1] if isinstance(v, str) else None


def _url(rtype: str, p: str, after: dict, name: str) -> tuple[str, str] | None:
    """Return (url, where) for a lookup, or None when the type or its location is not supported."""
    z, r, loc = _zone(after), _region(after), _loc(after)
    table: dict[str, Callable[[], tuple[str, str] | None]] = {
        "google_compute_instance": lambda: (f"{_C.format(p=p)}/zones/{z}/instances/{name}", f"zone {z}") if z else None,
        "google_compute_network": lambda: (f"{_C.format(p=p)}/global/networks/{name}", "this project"),
        "google_compute_firewall": lambda: (f"{_C.format(p=p)}/global/firewalls/{name}", "this project"),
        "google_compute_subnetwork": lambda: (f"{_C.format(p=p)}/regions/{r}/subnetworks/{name}", f"region {r}") if r else None,
        "google_compute_router": lambda: (f"{_C.format(p=p)}/regions/{r}/routers/{name}", f"region {r}") if r else None,
        "google_storage_bucket": lambda: (f"https://storage.googleapis.com/storage/v1/b/{name}", "Google Cloud Storage (names are global)"),
        "google_pubsub_topic": lambda: (f"https://pubsub.googleapis.com/v1/projects/{p}/topics/{name}", "this project"),
        "google_pubsub_subscription": lambda: (f"https://pubsub.googleapis.com/v1/projects/{p}/subscriptions/{name}", "this project"),
        "google_service_account": lambda: (f"https://iam.googleapis.com/v1/projects/{p}/serviceAccounts/{name}@{p}.iam.gserviceaccount.com", "this project"),
        "google_sql_database_instance": lambda: (f"https://sqladmin.googleapis.com/v1/projects/{p}/instances/{name}", "this project"),
        "google_cloud_run_v2_service": lambda: (f"https://run.googleapis.com/v2/projects/{p}/locations/{loc}/services/{name}", f"region {loc}") if loc else None,
        "google_container_cluster": lambda: (f"https://container.googleapis.com/v1/projects/{p}/locations/{loc}/clusters/{name}", f"location {loc}") if loc else None,
    }
    fn = table.get(rtype)
    return fn() if fn else None


def _name(rtype: str, after: dict) -> str | None:
    v = after.get("account_id") if rtype == "google_service_account" else after.get("name")
    return v if isinstance(v, str) and v else None


def _session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return AuthorizedSession(creds)


def taken(url: str, rtype: str, session=None) -> bool | None:
    """True if the resource exists, False if it is free, None if that cannot be told."""
    try:
        session = session or _session()
        code = session.get(url, timeout=20).status_code
    except Exception:  # noqa: BLE001 - a failed lookup must never block a plan by itself
        return None
    if code == 200:
        return True
    if code == 404:
        return False
    if code == 403 and rtype == "google_storage_bucket":
        return True  # a bucket we cannot read exists, and belongs to someone else
    return None


def existing_name_violations(plan: dict, project: str, check=taken) -> list[str]:
    out = []
    for rc in plan.get("resource_changes", []):
        actions = rc.get("change", {}).get("actions", [])
        if "create" not in actions or rc.get("mode") == "data":
            continue
        after = rc.get("change", {}).get("after") or {}
        rtype = rc.get("type", "")
        name = _name(rtype, after)
        if not name:
            continue
        found = _url(rtype, project, after, name)
        if not found:
            continue
        url, where = found
        if check(url, rtype) is True:
            kind = rtype.removeprefix("google_").replace("_", " ")
            out.append(f"{rc.get('address')}: the {kind} name '{name}' is already taken in {where}. "
                       "Choose a different name, or delete the existing one first.")
    return out
