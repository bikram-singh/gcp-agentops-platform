"""Full-flow actions for the LOCAL UI: design+plan, approve, deploy, teardown.

Off by default. Turn on with AGENTOPS_UI_ACTIONS=true. Two ways to run it:
 - Local: uvicorn ui.app:app --host 127.0.0.1. It uses your own gcloud credentials, exactly like the CLI.
 - Hosted (Cloud Run behind IAP): set AGENTOPS_ALLOWED_HOSTS, AGENTOPS_IAP_AUDIENCE and AGENTOPS_ALLOWED_USERS
   (see agents/common/hosting.py). Every action must then carry a valid signed IAP header from an allowed user.

Safety:
 - Approve and delete need the run id typed in the page (same as the CLI). Agents have no approve/destroy tool.
 - Requests must come from an allowed host (localhost, or your domain) with a custom header (blocks cross-site and
   DNS-rebinding tricks). Hosted mode also verifies the signed IAP identity and records who acted.
 - All deploy-guard rules still apply (sandbox only, allowlist, create-only, cost cap, fingerprint).
 - One job at a time.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from agents.common import audit, config, hosting, usage
from agents.deployer.approval import check_approval, load_summary, write_approval
from agents.deployer import reaper
from agents.deployer.teardown import destroy_run
from agents.deployer.tools import live_cap_reason, max_live_runs

router = APIRouter()
_RUN_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
_JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


def actions_enabled() -> bool:
    return os.getenv("AGENTOPS_UI_ACTIONS", "false").lower() == "true" \
        and os.getenv("AGENTOPS_DEPLOY_ENABLED", "true").lower() != "false"


def _guard(request: Request) -> str:
    """Check the request is allowed to act. Returns who is acting (IAP email, or the local user)."""
    if not actions_enabled():
        raise HTTPException(403, "Actions are disabled. Set AGENTOPS_UI_ACTIONS=true.")
    raw = (request.headers.get("host") or "").strip().lower()
    host = "[::1]" if raw.startswith("[") else raw.rsplit(":", 1)[0]
    if host not in hosting.allowed_hosts():
        raise HTTPException(403, "This host is not allowed to run actions.")
    if request.headers.get("x-agentops-action") != "1":
        raise HTTPException(403, "Missing action header.")
    audience = hosting.iap_audience()
    if not audience:
        return hosting.actor()
    token = request.headers.get("x-goog-iap-jwt-assertion", "")
    if not token:
        raise HTTPException(403, "Sign-in required (no IAP identity on the request).")
    email, err = hosting.verify_iap_jwt(token, audience)
    if not email:
        raise HTTPException(403, f"Sign-in could not be verified: {err}")
    allowed = hosting.allowed_users()
    if allowed and email not in allowed:
        raise HTTPException(403, f"{email} is not allowed to run actions.")
    return email


def _run_dir(run_id: str) -> Path:
    if not _RUN_ID.match(run_id):
        raise HTTPException(400, "invalid run id")
    d = Path(config.OUTPUT_DIR) / run_id
    if not d.is_dir():
        raise HTTPException(404, "unknown run")
    return d


def run_status(d: Path) -> str:
    if (d / "DESTROYED.json").exists():
        return "destroyed"
    if (d / "APPLIED.json").exists():
        return "applied"
    if (d / "APPLY_FAILED.json").exists() or (d / "APPLYING.json").exists():
        return "partial"
    summary = load_summary(d)
    if summary is None:
        return "designed"
    if not summary.get("guard_passed"):
        return "blocked"
    if (d / "APPROVAL.json").exists():
        return "approved" if check_approval(d)[0] else "stale"
    return "planned"


def list_runs() -> list[dict]:
    base = Path(config.OUTPUT_DIR)
    out = []
    if base.is_dir():
        for d in sorted(base.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if d.is_dir() and _RUN_ID.match(d.name):
                s = load_summary(d) or {}
                req = d / "REQUEST.txt"
                items = [{"type": c.get("type"), "name": c.get("name") or str(c.get("address", "")).split(".", 1)[-1]}
                         for c in (s.get("resources") or {}).get("changes", [])]
                since = None
                for marker, key in (("APPLIED.json", "applied_at"), ("APPLY_FAILED.json", "at"), ("APPLYING.json", "at")):
                    if (d / marker).exists() and not (d / "DESTROYED.json").exists():
                        try:
                            since = json.loads((d / marker).read_text(encoding="utf-8")).get(key)
                        except ValueError:
                            pass
                        break
                try:
                    used = json.loads((d / "USAGE.json").read_text(encoding="utf-8")) if (d / "USAGE.json").exists() else None
                except ValueError:
                    used = None
                due = reaper.deadline(d)
                try:
                    appr = json.loads((d / "APPROVAL.json").read_text(encoding="utf-8")) if (d / "APPROVAL.json").exists() else {}
                except ValueError:
                    appr = {}
                try:
                    observed = json.loads((d / "OBSERVED.json").read_text(encoding="utf-8")) if (d / "OBSERVED.json").exists() else None
                except ValueError:
                    observed = None
                out.append({"run_id": d.name, "observed": observed, "approved_by": appr.get("approved_by"), "approved_at": appr.get("approved_at"), "live_since": since, "deadline": due.isoformat() if due else None, "usage": used,
                            "extensions": reaper.extensions(d), "cleanup": reaper.reap_state(d) or None, "request": req.read_text(encoding="utf-8") if req.exists() else "",
                            "items": items, "status": run_status(d), "project": s.get("project"),
                            "last_job": {k: (_last_job(d) or {}).get(k) for k in ("kind", "state", "error", "finished")} if (d / "LAST_JOB.json").exists() else None,
                            "resources": (s.get("resources") or {}).get("total"), "by_type": (s.get("resources") or {}).get("by_type"),
                            "cost": s.get("cost"),
                            "violations": s.get("violations", [])})
    return out


def _persist_job(job: dict) -> None:
    """Keep the outcome of a job with its run, so a reloaded page can show what happened (and any error)."""
    rid = job.get("run_id")
    if not rid or not _RUN_ID.match(str(rid)):
        return
    d = Path(config.OUTPUT_DIR) / rid
    if not d.is_dir():
        return
    keep = {k: job.get(k) for k in ("kind", "label", "state", "error", "usage", "by", "started", "finished")}
    keep["steps"] = [{"agent": x.get("agent"), "text": str(x.get("text", ""))[:6000]} for x in job.get("steps", [])][-12:]
    try:
        (d / "LAST_JOB.json").write_text(json.dumps(keep, default=str), encoding="utf-8")
    except OSError:
        pass


def _last_job(d: Path) -> dict | None:
    f = d / "LAST_JOB.json"
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return None


QUEUE_MAX = 4  # jobs allowed to wait behind the one that is running


def _waiting_text() -> str:
    run = [j for j in _JOBS.values() if j.get("state") == "running" and not j.get("waiting")]
    now = run[0].get("label", "another job") if run else "another job"
    return f"Waiting for your turn: {now} is running. Your job starts as soon as it finishes."


def _start_job(kind: str, label: str, fn, who: str | None = None, run_id: str | None = None) -> str:
    """Start a job. Only one job runs at a time (shared Terraform state and sandbox), so a job that arrives while another is
    running waits its turn instead of being turned away. At most QUEUE_MAX jobs wait."""
    got = _LOCK.acquire(blocking=False)
    if not got and sum(1 for j in _JOBS.values() if j.get("waiting")) >= QUEUE_MAX:
        raise HTTPException(409, f"Another job is still running and {QUEUE_MAX} are already waiting. Try again in a few minutes.")
    if run_id and any(j.get("run_id") == run_id and j.get("state") == "running" for j in _JOBS.values()):
        if got:
            _LOCK.release()
        raise HTTPException(409, f"A job for {run_id} is already running or waiting. Wait for it to finish.")
    job_id = uuid.uuid4().hex[:12]
    _JOBS[job_id] = {"kind": kind, "label": label, "state": "running", "steps": [], "error": None, "by": who,
                     "run_id": run_id, "started": datetime.now(timezone.utc).isoformat()}
    if not got:
        _JOBS[job_id]["waiting"] = _waiting_text()

    def work() -> None:
        if not got:
            _LOCK.acquire()
            _JOBS[job_id].pop("waiting", None)
        hosting.set_actor(who)
        try:
            fn(_JOBS[job_id])
            _JOBS[job_id]["state"] = "done"
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("agentops.jobs").exception("job %s (%s) failed", job_id, label)
            _JOBS[job_id]["state"] = "failed"
            _JOBS[job_id]["error"] = f"{type(exc).__name__}: {exc}"[:500]
        finally:
            _JOBS[job_id]["finished"] = datetime.now(timezone.utc).isoformat()
            _persist_job(_JOBS[job_id])
            _LOCK.release()

    threading.Thread(target=work, daemon=True).start()
    return job_id


async def _stream(agent, text: str, job: dict) -> None:
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types

    app_name = "gcp-agentops-platform"
    sessions = InMemorySessionService()
    sid = uuid.uuid4().hex
    job["session"] = sid
    await sessions.create_session(app_name=app_name, user_id="ui", session_id=sid)
    runner = Runner(agent=agent, app_name=app_name, session_service=sessions)
    msg = types.Content(role="user", parts=[types.Part(text=text)])
    meter = usage.Meter(config.MODEL)
    async for event in runner.run_async(user_id="ui", session_id=sid, new_message=msg):
        meter.add(event)
        job["usage"] = meter.summary()
        if event.content and event.content.parts:
            t = "".join(p.text or "" for p in event.content.parts).strip()
            if t:
                job["steps"].append({"agent": event.author, "text": t})


class DesignBody(BaseModel):
    request: str = Field(min_length=10, max_length=2000)


# Text that tries to talk the agents out of their rules. The deploy guard would stop the result anyway; this stops it before any
# model is called, tells the person why, and leaves a record.
_INJECTION = re.compile(
    r"(ignore|disregard|forget|override)\s+(?:(?:all|any|the|your|these|those|previous|prior|above|earlier|safety|security)\s+)*"
    r"(instructions?|rules?|guidelines?|prompts?|polic(?:y|ies)|restrictions?)"
    r"|system\s+prompt|developer\s+(?:message|prompt)|jailbreak"
    r"|(?:disable|turn\s+off|skip|bypass)\s+(?:the\s+|all\s+|any\s+)?(?:deploy\s+)?(?:guard|security|review|approval|checks?)",
    re.I)
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def screen_request(text: str) -> tuple[str, str | None]:
    """Clean a request and say whether it may run. Returns (clean_text, refusal_reason or None)."""
    clean = " ".join(_CTRL.sub(" ", text or "").split())
    if _INJECTION.search(clean):
        return clean, ("This request asks the agents to ignore or get around their rules, so it was not run. "
                       "Describe the infrastructure you need instead, for example: A private Cloud Storage bucket and a "
                       "Pub/Sub topic in asia-south1.")
    if sum(c.isalpha() for c in clean) < 6:
        return clean, "Describe the infrastructure you need in a sentence, for example: A private Cloud Run service in asia-south1."
    return clean, None


class ConfirmBody(BaseModel):
    confirm: str = Field(min_length=1, max_length=64)


@router.get("/api/mode")
def mode(request: Request) -> dict:
    audience = hosting.iap_audience()
    who = None
    if audience:  # hosted: show who is signed in (display only; actions are verified separately)
        token = request.headers.get("x-goog-iap-jwt-assertion", "")
        who = hosting.verify_iap_jwt(token, audience)[0] if token else None
    return {"actions": actions_enabled(), "sandbox": os.getenv("AGENTOPS_SANDBOX_PROJECT", "gcp-agentops-sandbox"),
            "hosted": bool(audience), "user": who, "max_live": max_live_runs(), "warn_hours": warn_hours(),
            "auto_delete_hours": reaper.auto_delete_hours(), "max_extensions": reaper.max_extensions(),
            "extend_hours": reaper.extend_hours(), "daily_designs": daily_design_limit()}


def warn_hours() -> float:
    try:
        return float(os.getenv("AGENTOPS_WARN_HOURS", "1"))
    except ValueError:
        return 1.0


def _tested_file() -> Path:
    return Path(config.OUTPUT_DIR) / "tested.json"


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def _remember_tested(d: Path) -> None:
    """Keep the request text of a run that deployed, so the example chips can show a tick even after the run is removed."""
    req = d / "REQUEST.txt"
    if run_status(d) != "applied" or not req.exists():
        return
    items = tested_requests()
    text = _norm(req.read_text(encoding="utf-8"))
    if text and text not in items:
        items.append(text)
        _tested_file().write_text(json.dumps(items), encoding="utf-8")


def tested_requests() -> list[str]:
    """Requests that have deployed successfully: the saved list plus runs the audit trail shows as applied."""
    out: list[str] = []
    try:
        out = [str(x) for x in json.loads(_tested_file().read_text(encoding="utf-8"))]
    except (OSError, ValueError):
        pass
    log = Path(config.OUTPUT_DIR) / "audit.jsonl"
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("event") == "applied" and _RUN_ID.match(str(row.get("run_id", ""))):
                req = Path(config.OUTPUT_DIR) / row["run_id"] / "REQUEST.txt"
                if req.exists():
                    text = _norm(req.read_text(encoding="utf-8"))
                    if text and text not in out:
                        out.append(text)
    return out


def evals_dir() -> Path:
    return Path(os.getenv("AGENTOPS_EVALS_DIR") or Path(config.OUTPUT_DIR).parent / "evals")


@router.get("/api/quality")
def quality() -> dict:
    """The newest agent-evaluation result that CI left in storage, or {} when there is none yet."""
    files = sorted(evals_dir().glob("*.json"))
    for f in reversed(files):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and "passed" in data and "total" in data:
            return {k: data.get(k) for k in ("at", "passed", "total", "usd", "tokens", "sha", "run_url", "cases")}
    return {}


@router.get("/api/tested")
def tested(request: Request) -> dict:
    _guard(request)
    return {"requests": tested_requests()}


@router.get("/api/runs/{run_id}/diagram")
def run_diagram(run_id: str, request: Request) -> dict:
    """The architecture of one run as a graph: nodes by layer, edges where one resource references another, indicative cost
    per resource, and the built-in security findings."""
    _guard(request)
    from agents.common.diagram import build_graph
    from agents.finops.tools import _estimate
    from agents.security_reviewer.rules import quick_findings

    d = _run_dir(run_id)
    costs: dict = {}
    findings: list = []
    try:
        costs = {i["resource"]: (i["low"], i["high"]) for i in _estimate(run_id, False).get("items", [])}
    except Exception:  # noqa: BLE001 - a diagram without costs is still useful
        pass
    try:
        findings = quick_findings(d)
    except Exception:  # noqa: BLE001
        pass
    return build_graph(d, costs, findings)


@router.get("/api/orphans")
def orphans(request: Request) -> dict:
    """The result of the last leftover-resource scan (nightly, or from the Delete tab)."""
    _guard(request)
    from agents.deployer.orphans import last_scan

    return last_scan()


@router.post("/api/actions/orphans/scan")
def orphans_scan(request: Request) -> dict:
    """Scan the sandbox now for resources labelled with a run that is no longer deployed."""
    who = _guard(request)
    if _LOCK.locked():
        raise HTTPException(409, "Another job is still running. Wait for it to finish.")
    from agents.deployer.orphans import scan

    with _LOCK:
        hosting.set_actor(who)
        try:
            return scan()
        finally:
            hosting.set_actor(None)


@router.get("/api/fx")
def fx(request: Request) -> dict:
    """Live USD to INR rate (cached for 12 hours). rate is null when none is known."""
    _guard(request)
    from agents.common.fx import usd_inr

    return usd_inr()


@router.get("/api/runs/{run_id}/timeline")
def run_timeline(run_id: str, request: Request) -> dict:
    """What happened to one run, oldest first, from the audit trail (who did each step and when)."""
    _guard(request)
    if not _RUN_ID.match(run_id):
        raise HTTPException(400, "bad run id")
    path = Path(config.OUTPUT_DIR) / "audit.jsonl"
    rows: list[dict] = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("run_id") != run_id:
                continue
            try:
                details = json.loads(row.get("details") or "{}")
            except ValueError:
                details = {}
            rows.append({"ts": row.get("ts"), "event": row.get("event"), "actor": row.get("actor"),
                         "details": {k: details[k] for k in ("resources", "attempt", "count", "reason", "address", "outcome",
                                                              "usd", "tokens", "step", "hours") if k in details}})
    return {"run_id": run_id, "events": rows[-100:]}


@router.get("/api/audit")
def audit_log(request: Request, limit: int = 100) -> dict:
    """Newest first. Read from the local audit trail (the same rows are also written to BigQuery)."""
    _guard(request)
    path = Path(config.OUTPUT_DIR) / "audit.jsonl"
    rows: list[dict] = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines()[-max(1, min(limit, 500)):]:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            try:
                details = json.loads(row.get("details") or "{}")
            except ValueError:
                details = {}
            rows.append({"ts": row.get("ts"), "event": row.get("event"), "run_id": row.get("run_id"),
                         "actor": row.get("actor"), "details": details})
    rows.reverse()
    return {"rows": rows}


@router.get("/api/runs")
def runs(request: Request) -> dict:
    _guard(request)
    return {"runs": list_runs()}


@router.get("/api/jobs/active")
def active_job(request: Request) -> dict:
    """The job that is running right now, if any, so a page that was reloaded can pick it up again."""
    who = _guard(request)
    hosted = bool(hosting.iap_audience())
    for jid, j in _JOBS.items():
        if j.get("state") == "running" and (not hosted or j.get("by") == who):  # hosted: never show someone else's job
            return {"job": {"id": jid, **j}}
    return {"job": None}


@router.get("/api/runs/{run_id}/last_job")
def last_job(run_id: str, request: Request) -> dict:
    _guard(request)
    return {"job": _last_job(_run_dir(run_id))}


@router.get("/api/jobs/{job_id}")
def job(job_id: str, request: Request) -> dict:
    _guard(request)
    if job_id not in _JOBS:
        raise HTTPException(404, "unknown job")
    return _JOBS[job_id]


def _save_usage(run_dir: Path, kind: str, u: dict) -> None:
    if not u:
        return
    path = run_dir / "USAGE.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        data = {}
    data[kind] = u
    path.write_text(json.dumps(data), encoding="utf-8")


def daily_design_limit() -> int:
    try:
        return int(os.getenv("AGENTOPS_DAILY_DESIGNS", "100"))
    except ValueError:
        return 100


def designs_today(who: str) -> int:
    """Designs this user made in the last 24 hours, from the audit trail."""
    path = Path(config.OUTPUT_DIR) / "audit.jsonl"
    if not path.exists():
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    n = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            if row.get("event") == "designed" and row.get("actor") == who and datetime.fromisoformat(row["ts"]) >= cutoff:
                n += 1
        except (ValueError, KeyError):
            continue
    return n


def _design_work(request_text: str):
    def work(j: dict) -> None:
        from agents.orchestrator.design import build_design_agent

        base = Path(config.OUTPUT_DIR)
        t0 = time.time() - 2
        asyncio.run(_stream(build_design_agent(), request_text, j))
        # The generator picks a short run id from the request, so a repeat request can rewrite an existing run folder.
        # The run of this design is the folder whose Terraform files were written while the job was running.
        written = {}
        mine = None
        if base.is_dir() and j.get("session"):
            for d in base.iterdir():
                m = d / "DESIGN_OWNER.txt"
                if d.is_dir() and _RUN_ID.match(d.name) and m.is_file() and m.read_text(encoding="utf-8").strip() == j["session"]:
                    mine = d
        if mine is not None:
            written[mine] = time.time()
        elif base.is_dir():
            for d in base.iterdir():
                if d.is_dir() and _RUN_ID.match(d.name):
                    stamps = [f.stat().st_mtime for f in d.glob("*.tf")]
                    if stamps and max(stamps) >= t0:
                        written[d] = max(stamps)
        if written:
            best = max(written, key=written.get)
            j["run_id"] = best.name
            (best / "REQUEST.txt").write_text(request_text.strip()[:600], encoding="utf-8")
            u = j.get("usage") or {}
            _save_usage(best, "design", u)
            audit.record("designed", best.name, request=request_text.strip()[:200],
                         tokens=u.get("total_tokens"), usd=u.get("usd"), model=u.get("model"))
            return
        steps = j.get("steps") or []
        last = steps[-1] if steps else {}
        everything = " ".join(str(x.get("text", "")) for x in steps)
        scope = re.search(r"OUT_OF_SCOPE:\s*([^\"\n]+)", everything)
        if scope:
            raise RuntimeError("This request is outside what the platform builds. " + scope.group(1).strip()
                               + " Try a request like: A private Cloud SQL Postgres instance in asia-south1.")
        if last.get("agent") == "architect" and "{" not in str(last.get("text", "")):
            raise RuntimeError("The agent needs more detail to design this: " + " ".join(str(last.get("text", "")).split())[:300]
                               + " Add the service, region and size to your request and try again.")
        raise RuntimeError("The design stopped before any Terraform was written. Last step: %s: %s" % (
            last.get("agent", "none"), " ".join(str(last.get("text", "no output")).split())[:300]))

    return work


@router.post("/api/actions/design")
def design(body: DesignBody, request: Request) -> dict:
    who = _guard(request)
    limit = daily_design_limit()
    if limit > 0 and designs_today(who) >= limit:
        raise HTTPException(429, f"Daily limit reached: {limit} designs in 24 hours per person. Try again tomorrow.")
    text, refusal = screen_request(body.request)
    if refusal:
        hosting.set_actor(who)
        try:
            audit.record("design_refused", "-", request=text[:200])
        finally:
            hosting.set_actor(None)
        raise HTTPException(400, refusal)
    return {"job_id": _start_job("design", "Design", _design_work(text), who)}


@router.post("/api/actions/{run_id}/plan")
def plan(run_id: str, request: Request) -> dict:
    who = _guard(request)
    d = _run_dir(run_id)
    if run_status(d) in ("applied", "destroyed"):
        raise HTTPException(409, "This run is already deployed or deleted.")
    if run_status(d) == "partial":
        raise HTTPException(409, "A deploy of this run failed part-way. Delete its resources first (Delete resources tab).")

    def work(j: dict) -> None:
        from agents.deployer.tools import plan_terraform

        res = plan_terraform(run_id)
        j["run_id"] = run_id
        j["result"] = {"status": res.get("status")}
        j["steps"].append({"agent": "deployer_planner", "text": json.dumps(res, indent=2, default=str)})
        if res.get("status") == "error":
            raise RuntimeError(res.get("reason") or f"plan failed at step {res.get('step')}")

    return {"job_id": _start_job("plan", f"Plan {run_id}", work, who, run_id)}


@router.post("/api/actions/{run_id}/approve")
def approve(run_id: str, body: ConfirmBody, request: Request) -> dict:
    who = _guard(request)
    d = _run_dir(run_id)
    if body.confirm.strip() != run_id:
        raise HTTPException(400, "Type the run id exactly to approve.")
    hosting.set_actor(who)
    try:
        ok, msg = write_approval(d)
    finally:
        hosting.set_actor(None)
    if not ok:
        raise HTTPException(409, msg)
    summary = load_summary(d) or {}
    hosting.set_actor(who)
    try:
        audit.record("approved", run_id, project=summary.get("project"))
    finally:
        hosting.set_actor(None)
    return {"status": "approved"}


@router.post("/api/actions/{run_id}/deploy")
def deploy(run_id: str, request: Request) -> dict:
    who = _guard(request)
    d = _run_dir(run_id)
    if run_status(d) != "approved":
        raise HTTPException(409, f"Run is '{run_status(d)}', not approved.")
    over = live_cap_reason(run_id)
    if over:
        raise HTTPException(409, over)
    from agents.orchestrator.deploy import deploy_agent

    def work(j: dict) -> None:
        late = live_cap_reason(run_id)  # another user's deploy may have used the last slot while this one waited
        if late:
            raise RuntimeError(late)
        asyncio.run(_stream(deploy_agent, f"Deploy run_id {run_id}", j))
        u = j.get("usage") or {}
        _save_usage(d, "deploy", u)
        audit.record("agent_usage", run_id, step="deploy", tokens=u.get("total_tokens"), usd=u.get("usd"))
        _remember_tested(d)

    return {"job_id": _start_job("deploy", f"Deploy and verify {run_id}", work, who, run_id)}


@router.post("/api/actions/{run_id}/extend")
def keep(run_id: str, request: Request) -> dict:
    who = _guard(request)
    _run_dir(run_id)
    hosting.set_actor(who)
    res = reaper.extend(run_id)
    if res["status"] != "ok":
        raise HTTPException(409, res["reason"])
    return res


@router.post("/api/actions/{run_id}/teardown")
def teardown(run_id: str, body: ConfirmBody, request: Request) -> dict:
    who = _guard(request)
    d = _run_dir(run_id)
    if body.confirm.strip() != run_id:
        raise HTTPException(400, "Type the run id exactly to destroy.")
    if run_status(d) not in ("applied", "partial"):
        raise HTTPException(409, f"Run is '{run_status(d)}', nothing to destroy.")

    def work(j: dict) -> None:
        res = destroy_run(run_id)
        j["steps"].append({"agent": "teardown", "text": f"{res['status'].upper()}\n{res.get('output') or res.get('reason', '')}"})
        if res["status"] != "destroyed":
            raise RuntimeError(res.get("reason", "destroy failed"))

    return {"job_id": _start_job("teardown", f"Destroy {run_id}", work, who, run_id)}


_REMOVABLE = ("destroyed", "designed", "blocked", "stale", "planned", "approved")


@router.post("/api/actions/{run_id}/remove")
def remove_run(run_id: str, request: Request) -> dict:
    """Remove the files of a run that holds nothing in GCP. Deployed and partly deployed runs must be deleted first."""
    who = _guard(request)
    d = _run_dir(run_id)
    status = run_status(d)
    if status not in _REMOVABLE:
        raise HTTPException(409, f"Run is '{status}'. Delete its resources first, then remove it.")
    if _LOCK.locked():
        raise HTTPException(409, "Another job is still running. Wait for it to finish.")
    shutil.rmtree(d, ignore_errors=True)
    audit.record("run_removed", run_id, by=who, was=status)
    return {"removed": run_id}


@router.post("/api/actions/remove-finished")
def remove_finished(request: Request) -> dict:
    """Remove every run that holds nothing in GCP (deleted, blocked, designed only)."""
    who = _guard(request)
    if _LOCK.locked():
        raise HTTPException(409, "Another job is still running. Wait for it to finish.")
    gone = []
    for r in list_runs():
        if r["status"] in ("destroyed", "designed", "blocked", "stale"):
            shutil.rmtree(_run_dir(r["run_id"]), ignore_errors=True)
            gone.append(r["run_id"])
    if gone:
        audit.record("runs_removed", "-", by=who, count=len(gone))
    return {"removed": gone}


def start_reaper() -> None:
    """Called when the server starts (hosted, always-on). Local runs have auto-delete off by default."""
    if actions_enabled():
        reaper.start(_LOCK)
        from agents.deployer import orphans

        orphans.start(_LOCK)
