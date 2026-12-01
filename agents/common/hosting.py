"""Settings that only matter when the UI is hosted (Cloud Run) instead of run on your laptop.

Everything here is off unless its environment variable is set, so the local CLI and local UI behave exactly as before.

  AGENTOPS_STATE_BUCKET   Cloud Storage bucket for Terraform state. A `_backend.tf` is written into each run so
                          state survives container restarts and has proper locking.
  AGENTOPS_TF_LOCAL_DIR   Local disk folder (e.g. /tmp/tf) for Terraform's working data and the provider cache.
                          Keeps `.terraform/` (hundreds of MB) off the mounted bucket. It is rebuilt with `init` when missing.
  AGENTOPS_IAP_AUDIENCE   Cloud Run IAP audience; when set the UI verifies the signed IAP header on every action.
  AGENTOPS_ALLOWED_USERS  Comma list of emails allowed to act (checked again in the app, on top of IAP).
  AGENTOPS_ALLOWED_HOSTS  Comma list of extra host names the UI answers on (the custom domain).
"""
from __future__ import annotations

import contextvars
import getpass
import os
import shutil
import subprocess
from pathlib import Path

_ACTOR: contextvars.ContextVar[str | None] = contextvars.ContextVar("agentops_actor", default=None)
IAP_ISSUER = "https://cloud.google.com/iap"
IAP_CERTS_URL = "https://www.gstatic.com/iap/verify/public_key"


def set_actor(name: str | None) -> None:
    _ACTOR.set(name)


def actor() -> str:
    """Who is acting: the signed-in IAP user when hosted, otherwise the local OS user."""
    return _ACTOR.get() or getpass.getuser()


def _csv(name: str) -> list[str]:
    return [p.strip().lower() for p in os.getenv(name, "").split(",") if p.strip()]


def allowed_hosts() -> set[str]:
    return {"localhost", "127.0.0.1", "[::1]", *_csv("AGENTOPS_ALLOWED_HOSTS")}


def allowed_users() -> list[str]:
    return _csv("AGENTOPS_ALLOWED_USERS")


def iap_audience() -> str:
    return os.getenv("AGENTOPS_IAP_AUDIENCE", "").strip()


def verify_iap_jwt(token: str, audience: str) -> tuple[str | None, str]:
    """Return (email, error). Verifies Google's signature, audience and issuer on the IAP header."""
    try:
        from google.auth.transport import requests as g_requests
        from google.oauth2 import id_token

        claims = id_token.verify_token(token, g_requests.Request(), audience=audience, certs_url=IAP_CERTS_URL)
        if claims.get("iss") != IAP_ISSUER:
            return None, "invalid issuer"
        email = (claims.get("email") or "").lower()
        return (email or None), ("" if email else "no email in token")
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {str(exc)[:120]}"


def tf_local_root() -> Path | None:
    root = os.getenv("AGENTOPS_TF_LOCAL_DIR", "").strip()
    return Path(root) if root else None


def tf_env(run_dir: Path) -> dict[str, str]:
    """Extra environment for a Terraform process working in run_dir."""
    root = tf_local_root()
    if root is None:
        return {}
    data = root / "data" / run_dir.name
    cache = root / "plugin-cache"
    data.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    return {"TF_DATA_DIR": str(data), "TF_PLUGIN_CACHE_DIR": str(cache)}


def needs_init(run_dir: Path) -> bool:
    """True when Terraform's local working data is missing (e.g. after a container restart)."""
    root = tf_local_root()
    return root is not None and not (root / "data" / run_dir.name / "providers").exists() \
        and not (root / "data" / run_dir.name / "terraform.tfstate").exists()


def write_backend(run_dir: Path, run_id: str) -> bool:
    """Write _backend.tf so state lives in Cloud Storage. Returns True when a backend was written."""
    bucket = os.getenv("AGENTOPS_STATE_BUCKET", "").strip()
    if not bucket:
        return False
    body = (
        "terraform {\n"
        '  backend "gcs" {\n'
        f'    bucket = "{bucket}"\n'
        f'    prefix = "tfstate/{run_id}"\n'
        "  }\n"
        "}\n"
    )
    path = run_dir / "_backend.tf"
    if not path.exists() or path.read_text(encoding="utf-8") != body:
        path.write_text(body, encoding="utf-8", newline="\n")
    return True


_SYNC_BACK = ("tfplan", ".terraform.lock.hcl")


def _copy(src: Path, dst: Path) -> None:
    shutil.copyfile(src, dst)  # contents only: a Cloud Storage mount does not allow chmod/utime


def run_terraform(args: list[str], run_dir: Path, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess:
    """Run terraform. Hosted: in a local working copy of run_dir, because the Cloud Storage mount refuses the
    chmod that Terraform does on its lock file. Inputs (*.tf, tfplan, lock file) are copied in first and the
    results (tfplan, lock file, reformatted *.tf) are copied back, so run_dir stays the source of truth."""
    root = tf_local_root()
    if root is None:
        return subprocess.run(["terraform", *args], cwd=run_dir, capture_output=True, text=True, timeout=timeout, env=env)
    work = root / "work" / run_dir.name
    work.mkdir(parents=True, exist_ok=True)
    for old in work.glob("*.tf"):
        if not (run_dir / old.name).exists():
            old.unlink()
    for f in run_dir.glob("*.tf"):
        _copy(f, work / f.name)
    for name in _SYNC_BACK:
        if (run_dir / name).exists():
            _copy(run_dir / name, work / name)
    try:
        return subprocess.run(["terraform", *args], cwd=work, capture_output=True, text=True, timeout=timeout, env=env)
    finally:
        for f in work.glob("*.tf"):
            target = run_dir / f.name
            if not target.exists() or target.read_bytes() != f.read_bytes():
                _copy(f, target)
        for name in _SYNC_BACK:
            if (work / name).exists():
                _copy(work / name, run_dir / name)
