"""Deployer tools. Two actions only: plan (read-only) and apply (an approved, saved plan).

There is deliberately NO destroy tool here: teardown is a human command (scripts/teardown.py).
Guards: sandbox project only, never the platform project, static security review first, resource
allowlist, create-only changes, cost cap, and a human approval fingerprint before apply.
"""
import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from agents.common import audit, config, hosting
from agents.finops.tools import estimate_cost
from agents.security_reviewer.rules import review_directory

from .approval import check_approval, plan_fingerprint
from .guard import evaluate_plan, summarize_plan
from .exists import existing_name_violations
from .labels import write_labels

PLATFORM_PROJECT = "gcp-agentops-platform"  # only the default; the real value comes from AGENTOPS_PLATFORM_PROJECT / GOOGLE_CLOUD_PROJECT


def platform_project() -> str:
    """The project the UI itself runs in. The sandbox must never be this project. Set in Terraform (var.project_id) or .env."""
    return (os.getenv("AGENTOPS_PLATFORM_PROJECT") or os.getenv("GOOGLE_CLOUD_PROJECT") or PLATFORM_PROJECT).strip()
_RUN_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def sandbox_project() -> str:
    return os.getenv("AGENTOPS_SANDBOX_PROJECT", "gcp-agentops-sandbox").strip()


def service_project() -> str:
    """Optional second sandbox project for the Shared VPC chip (the service project). Empty means the feature is off."""
    return os.getenv("AGENTOPS_SERVICE_PROJECT", "").strip()


def uses_service_project(run_dir: Path) -> bool:
    """True when the run's Terraform declares the variable service_project_id (a Shared VPC design)."""
    return any(re.search(r'variable\s+"service_project_id"', tf.read_text(encoding="utf-8", errors="ignore"))
               for tf in Path(run_dir).glob("*.tf"))


def project_args(run_dir: Path, project: str) -> list[str]:
    """The -var arguments of every Terraform command. service_project_id is passed only to designs that declare it,
    because Terraform refuses a -var for a variable that does not exist."""
    args = ["-var", f"project_id={project}"]
    sp = service_project()
    if sp and uses_service_project(run_dir):
        args += ["-var", f"service_project_id={sp}"]
    return args


def shared_vpc_problem(host: str, service: str, session=None) -> str | None:
    """Why Shared VPC is not ready between the two projects, or None when it is (or when that cannot be told)."""
    try:
        session = session or _gcp_session()
        base = f"https://compute.googleapis.com/compute/v1/projects/{host}"
        proj = session.get(base, timeout=20)
        if proj.status_code != 200:
            return None
        if proj.json().get("xpnProjectStatus") != "HOST":
            return (f"Shared VPC is not enabled: {host} is not a Shared VPC host project yet. A person with the Shared VPC Admin role "
                    f"must enable it once (see docs/shared-vpc-setup.md).")
        res = session.get(base + "/getXpnResources", timeout=20)
        if res.status_code != 200:
            return None
        ids = {r.get("id") for r in res.json().get("resources", [])}
        if service not in ids:
            return (f"Shared VPC is not attached: {service} is not a service project of {host} yet. A person with the Shared VPC Admin "
                    f"role must attach it once (see docs/shared-vpc-setup.md).")
    except Exception:  # noqa: BLE001 - a lookup that fails must never block a plan by itself
        return None
    return None


def _gcp_session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return AuthorizedSession(creds)


def max_monthly_usd() -> float:
    """The monthly cost cap in USD, which is what the cost estimates are in.

    The cap is set in rupees (AGENTOPS_MAX_MONTHLY_INR) and converted with the live USD to INR rate, so the rupee figure shown in the
    UI stays the same round number. If no rate is known, AGENTOPS_MAX_MONTHLY_USD (default 275) is used instead.
    """
    try:
        inr = float(os.getenv("AGENTOPS_MAX_MONTHLY_INR", "0") or 0)
    except ValueError:
        inr = 0.0
    if inr > 0:
        from agents.common.fx import usd_inr

        rate = usd_inr().get("rate")
        if rate:
            return round(inr / rate, 4)
    try:
        return float(os.getenv("AGENTOPS_MAX_MONTHLY_USD", "275"))
    except ValueError:
        return 275.0


def max_live_runs() -> int:
    try:
        return max(1, int(os.getenv("AGENTOPS_MAX_LIVE_RUNS", "3")))
    except ValueError:
        return 3


# APPLYING.json is written before Terraform starts. If the server restarts in the middle of an apply, the run still counts as live,
# so the 30-minute auto-delete and the Delete tab can clean up whatever was created.
LIVE_MARKERS = ("APPLIED.json", "APPLY_FAILED.json", "APPLYING.json")


def live_runs() -> list[str]:
    """Runs that have resources in the sandbox right now (deployed, or a deploy that failed part-way)."""
    base = Path(config.OUTPUT_DIR)
    if not base.is_dir():
        return []
    return sorted(d.name for d in base.iterdir()
                  if d.is_dir() and any((d / m).exists() for m in LIVE_MARKERS))


def total_max_usd() -> float:
    """Ceiling on the combined worst-case monthly cost of every run live at the same time (AGENTOPS_TOTAL_MAX_INR, default 1 lakh)."""
    try:
        inr = float(os.getenv("AGENTOPS_TOTAL_MAX_INR", "100000") or 0)
    except ValueError:
        inr = 100000.0
    if inr > 0:
        from agents.common.fx import usd_inr

        rate = usd_inr().get("rate")
        if rate:
            return round(inr / rate, 4)
        return round(inr / 90.0, 4)
    return float("inf")


def _plan_high(run_id: str) -> float:
    try:
        data = json.loads((Path(config.OUTPUT_DIR) / run_id / "plan_summary.json").read_text(encoding="utf-8"))
        return float(data.get("cost", {}).get("high", 0) or 0)
    except (OSError, ValueError):
        return 0.0


def live_cap_reason(run_id: str) -> str | None:
    live = [r for r in live_runs() if r != run_id]
    if len(live) >= max_live_runs():
        return (f"{len(live)} runs are already deployed in the sandbox (limit {max_live_runs()}): {', '.join(live)}. "
                "Delete one in the Delete resources tab first.")
    total = _plan_high(run_id) + sum(_plan_high(r) for r in live)
    if live and total > total_max_usd():
        return (f"The worst-case monthly cost of this run together with the {len(live)} already deployed ({', '.join(live)}) is about USD {total:,.0f}, "
                f"above the combined cap of USD {total_max_usd():,.0f}. Delete one in the Delete resources tab first.")
    return None


def _run_tf_once(args: list[str], cwd: Path, timeout: int = 900) -> subprocess.CompletedProcess:
    env = {**os.environ, "TF_IN_AUTOMATION": "1", "TF_INPUT": "0", **hosting.tf_env(cwd)}
    # Never let the platform project (from .env / gcloud) leak in as the provider's default project.
    sandbox = sandbox_project()
    for key in ("GOOGLE_PROJECT", "GOOGLE_CLOUD_PROJECT", "GCLOUD_PROJECT", "CLOUDSDK_CORE_PROJECT"):
        env[key] = sandbox
    # Some Google APIs (Cloud SQL Admin, for one) check that the API is enabled in the project that is *billed* for the call, which
    # by default is the project the caller's service account lives in (the platform project). Bill the sandbox instead, where
    # Terraform enables the APIs the design needs.
    env["USER_PROJECT_OVERRIDE"] = "true"
    env["GOOGLE_BILLING_PROJECT"] = sandbox
    # Hosted: Terraform's working data lives on local disk and is gone after a restart, so rebuild it first.
    if args and args[0] not in ("init", "fmt", "version") and hosting.needs_init(cwd):
        init = hosting.run_terraform(["init", "-input=false", "-no-color"], cwd, env, timeout)
        if init.returncode != 0:
            return init
    return hosting.run_terraform(args, cwd, env, timeout)


STALE_LOCK_MINUTES = 75  # longer than the longest apply or destroy (60 minutes), so a lock this old is a leftover
_LOCK_ID = re.compile(r"^\s*ID:\s+(\d+)\s*$", re.M)
_LOCK_AT = re.compile(r"^\s*Created:\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", re.M)


def stale_lock_id(output: str, now: datetime | None = None) -> str | None:
    """The id of a Terraform state lock that was left behind by a job that died, or None if the lock is recent or unreadable."""
    if "Error acquiring the state lock" not in output:
        return None
    lid, at = _LOCK_ID.search(output), _LOCK_AT.search(output)
    if not lid or not at:
        return None
    try:
        created = datetime.strptime(at.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    age = (now or datetime.now(timezone.utc)) - created
    return lid.group(1) if age.total_seconds() > STALE_LOCK_MINUTES * 60 else None


def run_tf(args: list[str], cwd: Path, timeout: int = 900) -> subprocess.CompletedProcess:
    """Run Terraform. Only one job runs at a time in this app, so a state lock older than STALE_LOCK_MINUTES was left by a job that
    died (a restart, a crash). It is released and the command is retried once, and the release is audited."""
    res = _run_tf_once(args, cwd, timeout)
    if res.returncode != 0 and args and args[0] in ("plan", "apply", "destroy", "import", "refresh"):
        lock_id = stale_lock_id(res.stdout + res.stderr)
        if lock_id:
            env = {**os.environ, "TF_IN_AUTOMATION": "1", **hosting.tf_env(cwd)}
            un = hosting.run_terraform(["force-unlock", "-force", lock_id], cwd, env, 120)
            audit.record("state_lock_released", cwd.name, lock_id=lock_id, ok=un.returncode == 0)
            if un.returncode == 0:
                return _run_tf_once(args, cwd, timeout)
    return res


def _tail(cp: subprocess.CompletedProcess, n: int = 3000) -> str:
    return (cp.stdout + cp.stderr)[-n:]


def _prepare(run_id: str) -> tuple[Path | None, dict | None]:
    if os.getenv("AGENTOPS_DEPLOY_ENABLED", "true").lower() == "false":
        return None, {"status": "refused",
                      "reason": "Planning and deploying are disabled in this environment (design-only). "
                                "Run the plan, approve and deploy steps from your own machine."}
    if not _RUN_ID.match(run_id):
        return None, {"status": "refused", "reason": "invalid run_id"}
    project = sandbox_project()
    if not project or project in (platform_project(), PLATFORM_PROJECT):
        return None, {"status": "refused", "reason": "AGENTOPS_SANDBOX_PROJECT must be set to a project other than the platform project"}
    run_dir = Path(config.OUTPUT_DIR) / run_id
    if not run_dir.is_dir():
        return None, {"status": "refused", "reason": f"no Terraform files for run_id {run_id!r}"}
    return run_dir, None


def plan_terraform(run_id: str) -> dict:
    """Create a saved Terraform plan for the sandbox project and check it against the deploy guard.

    Nothing is created in GCP. The result says whether the plan is allowed to be approved.

    Args:
        run_id: The run_id of the generated Terraform.

    Returns:
        dict with status ('planned', 'blocked', 'refused' or 'error'), project, resource summary,
        cost estimate, violations and next steps for the human.
    """
    run_dir, refusal = _prepare(run_id)
    if refusal:
        return refusal
    project = sandbox_project()

    # A new plan replaces the old one, so an earlier approval (of a different plan) must not linger.
    (run_dir / "APPROVAL.json").unlink(missing_ok=True)
    review = review_directory(run_dir)
    if review["verdict"] != "PASS":
        fails = [f"{f['rule']}: {f['resource']}: {f['message']}" for f in review["findings"] if f["severity"] == "FAIL"]
        audit.record("plan_blocked", run_id, project=project, reason="security review", violations=fails)
        return {"status": "blocked", "violations": fails + review["parse_errors"]}

    cost = estimate_cost(run_id)
    if "error" in cost:
        return {"status": "error", "reason": cost["error"]}

    if uses_service_project(run_dir):
        sp = service_project()
        if not sp:
            return {"status": "blocked", "violations": ["Shared VPC needs a service project: set AGENTOPS_SERVICE_PROJECT "
                                                          "(Terraform variable service_project_id) as described in docs/shared-vpc-setup.md."]}
        if sp in (project, platform_project(), PLATFORM_PROJECT):
            return {"status": "blocked", "violations": ["The service project must be a different project from the sandbox and the platform project."]}
        problem = shared_vpc_problem(project, sp)
        if problem:
            audit.record("plan_blocked", run_id, project=project, reason="shared vpc not ready")
            return {"status": "blocked", "violations": [problem]}
    hosting.write_backend(run_dir, run_id)
    write_labels(run_dir, run_id)
    try:
        init = run_tf(["init", "-input=false", "-no-color"], run_dir)
        if init.returncode != 0:
            return {"status": "error", "step": "init", "output": _tail(init)}
        plan = run_tf(["plan", "-input=false", "-no-color", "-out=tfplan", *project_args(run_dir, project)], run_dir)
        if plan.returncode != 0:
            return {"status": "error", "step": "plan", "output": _tail(plan)}
        shown = run_tf(["show", "-json", "tfplan"], run_dir)
        if shown.returncode != 0:
            return {"status": "error", "step": "show", "output": _tail(shown)}
        plan_json = json.loads(shown.stdout)
    except FileNotFoundError:
        return {"status": "error", "reason": "terraform binary not found on PATH"}
    except (subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}

    violations = evaluate_plan(plan_json, cost["total_high"], max_monthly_usd(), project, service_project=service_project() or None)
    violations += existing_name_violations(plan_json, project)
    summary = {
        "run_id": run_id,
        "project": project,
        "planned_at": datetime.now(timezone.utc).isoformat(),
        "guard_passed": not violations,
        "violations": violations,
        "resources": summarize_plan(plan_json),
        "cost": {"low": cost["total_low"], "high": cost["total_high"], "cap": max_monthly_usd()},
        "fingerprint": plan_fingerprint(run_dir),
    }
    (run_dir / "plan_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    audit.record("planned", run_id, project=project, guard_passed=not violations, total=summary["resources"]["total"])
    if violations:
        return {"status": "blocked", "violations": violations}
    return {
        "status": "planned",
        "project": project,
        "resources": summary["resources"],
        "cost": summary["cost"],
        "next_steps": [f"python -m scripts.approve {run_id}", f"python -m scripts.deploy_local {run_id}",
                       f"python -m scripts.teardown {run_id}  (destroy when finished)"],
    }


def _mark_partial(run_dir: Path, run_id: str, why: str) -> None:
    """A failed apply may have created some resources. Mark the run so the human can delete what exists."""
    (run_dir / "APPLY_FAILED.json").write_text(
        json.dumps({"run_id": run_id, "why": why, "at": datetime.now(timezone.utc).isoformat()}, indent=2),
        encoding="utf-8")
    (run_dir / "APPLYING.json").unlink(missing_ok=True)


def _replan_within_approval(run_dir: Path, summary: dict, adopted: set | None = None) -> tuple[dict | None, str | None]:
    """Plan again after a stale-plan error. Returns (info, None) if the new plan is safe to apply, else (None, reason).

    Safe means: the guard still passes and every change is a create that the human already approved.
    Resources that already exist (done by an earlier partial apply) simply drop out of the plan.
    """
    project = summary["project"]
    plan = run_tf(["plan", "-input=false", "-no-color", "-out=tfplan", *project_args(run_dir, project)], run_dir)
    if plan.returncode != 0:
        return None, "planning again failed: " + _tail(plan, 600)
    shown = run_tf(["show", "-json", "tfplan"], run_dir)
    if shown.returncode != 0:
        return None, "could not read the new plan."
    try:
        plan_json = json.loads(shown.stdout)
    except json.JSONDecodeError:
        return None, "could not read the new plan."
    violations = evaluate_plan(plan_json, summary["cost"]["high"], max_monthly_usd(), project, adopted or set(), service_project=service_project() or None)
    if violations:
        return None, "; ".join(violations)
    approved = {c["address"] for c in summary["resources"]["changes"]}
    new = summarize_plan(plan_json)["changes"]
    extra = sorted(c["address"] for c in new if c["address"] not in approved)
    if extra:
        return None, "it contains changes that were not approved: " + ", ".join(extra) + "."
    return {"to_create": len(new), "already_done": len(approved) - len(new)}, None


# Google's APIs are eventually consistent: a resource that was just created can briefly read as "not found" when the next
# resource asks for it (for example an IAM binding on a new Pub/Sub subscription). Terraform simply continues from where it
# stopped, so these errors are retried automatically instead of failing the whole run.
TRANSIENT_RETRIES = 3
TRANSIENT_WAIT_SECONDS = 30
_TRANSIENT = ("error retrieving iam policy", "error 404: resource not found", "notfound", "error 409: there were concurrent",
              "error 503", "error 429", "temporarily unavailable", "try again", "context deadline exceeded",
              "connection reset", "eventual consistency", "does not exist", "has not been used in project",
              "is disabled", "service_disabled", "actas")


def _is_transient(text: str) -> bool:
    low = text.lower()
    return "alreadyexists" not in low and "already exists" not in low and any(t in low for t in _TRANSIENT)


# Resources that already exist in the sandbox under the same name (left by an earlier run, or created before an error) can be
# adopted into this run's state instead of failing: the platform imports them, plans again inside what the human approved,
# and carries on. Only these types, only the sandbox project, only addresses that were in the approved plan.
IMPORT_ID = {
    "google_storage_bucket": lambda p, n: f"{p}/{n}",
    "google_pubsub_topic": lambda p, n: f"projects/{p}/topics/{n}",
    "google_pubsub_subscription": lambda p, n: f"projects/{p}/subscriptions/{n}",
    "google_service_account": lambda p, n: f"projects/{p}/serviceAccounts/{n}@{p}.iam.gserviceaccount.com",
}
_ADDR = re.compile(r'with (google_[a-z0-9_]+\.[^\s,]+),')


def _adopt_existing(run_dir: Path, summary: dict, output: str) -> list[str]:
    """Import resources that failed with 'already exists'. Returns the addresses that were imported."""
    low = output.lower()
    if "already exist" not in low and "alreadyexists" not in low and "error 409" not in low:
        return []
    project = summary["project"]
    known = {c["address"]: c for c in summary["resources"]["changes"]}
    done = []
    for addr in dict.fromkeys(_ADDR.findall(output)):
        change = known.get(addr)
        make_id = IMPORT_ID.get(change["type"]) if change else None
        if not make_id or not change.get("name"):
            continue
        res = run_tf(["import", "-input=false", "-no-color", *project_args(run_dir, project), addr,
                      make_id(project, change["name"])], run_dir)
        if res.returncode == 0:
            audit.record("adopted_existing", run_dir.name, project=project, address=addr)
            done.append(addr)
    return done


def apply_plan(run_id: str) -> dict:
    """Apply the saved, human-approved plan to the sandbox project. Refuses if not approved.

    Args:
        run_id: The run_id that was planned and approved.

    Returns:
        dict with status ('applied', 'refused' or 'error') and output.
    """
    run_dir, refusal = _prepare(run_id)
    if refusal:
        return refusal
    if (run_dir / "APPLIED.json").exists():
        return {"status": "refused", "reason": "this run was already applied; plan again for changes"}
    ok, reason = check_approval(run_dir)
    if not ok:
        audit.record("apply_refused", run_id, reason=reason)
        return {"status": "refused", "reason": reason}
    summary = json.loads((run_dir / "plan_summary.json").read_text(encoding="utf-8"))
    if summary["project"] != sandbox_project():
        return {"status": "refused", "reason": "sandbox project changed since planning; plan again"}
    over = live_cap_reason(run_id)
    if over:
        audit.record("apply_refused", run_id, reason="live run limit")
        return {"status": "refused", "reason": over}
    (run_dir / "APPLYING.json").write_text(
        json.dumps({"run_id": run_id, "at": datetime.now(timezone.utc).isoformat()}, indent=2), encoding="utf-8")
    try:
        result = run_tf(["apply", "-input=false", "-no-color", "tfplan"], run_dir, timeout=3600)
    except FileNotFoundError:
        (run_dir / "APPLYING.json").unlink(missing_ok=True)
        return {"status": "error", "reason": "terraform binary not found on PATH"}
    except subprocess.TimeoutExpired:
        audit.record("apply_timeout", run_id)
        _mark_partial(run_dir, run_id, "timeout")
        return {"status": "error", "reason": "terraform apply timed out; check the sandbox project and state"}
    replanned = None
    if result.returncode != 0 and "saved plan is stale" in (result.stdout + result.stderr).lower():
        # Something changed in the state since planning (for example an earlier failed apply created part of it).
        # Plan again; go on only if the new plan is a subset of what the human approved.
        replanned, problem = _replan_within_approval(run_dir, summary)
        if problem:
            audit.record("apply_failed", run_id, project=summary["project"], reason="stale plan, " + problem)
            _mark_partial(run_dir, run_id, "stale plan")
            return {"status": "error", "step": "replan",
                    "reason": "The saved plan was stale and the new plan is not within what you approved: " + problem
                              + " Create the plan again and approve it again."}
        result = run_tf(["apply", "-input=false", "-no-color", "tfplan"], run_dir, timeout=3600)
    retries = 0
    retry_blocked = None
    while result.returncode != 0 and retries < TRANSIENT_RETRIES and _is_transient(result.stdout + result.stderr):
        retries += 1
        time.sleep(TRANSIENT_WAIT_SECONDS * retries)  # 20 s, 40 s, 60 s: let Google catch up a little longer each time
        again, problem = _replan_within_approval(run_dir, summary)
        if problem:
            retry_blocked = problem
            audit.record("apply_retry_blocked", run_id, project=summary["project"], attempt=retries, reason=problem[:300])
            break
        replanned = again
        audit.record("apply_retry", run_id, project=summary["project"], attempt=retries)
        result = run_tf(["apply", "-input=false", "-no-color", "tfplan"], run_dir, timeout=3600)
    adopted: list[str] = []
    adopt_problem = None
    if result.returncode != 0:
        adopted = _adopt_existing(run_dir, summary, result.stdout + result.stderr)
        if adopted:
            again, problem = _replan_within_approval(run_dir, summary, set(adopted))
            if not problem:
                replanned = again
                result = run_tf(["apply", "-input=false", "-no-color", "tfplan"], run_dir, timeout=3600)
            else:
                adopt_problem = problem
                audit.record("adopt_blocked", run_id, project=summary["project"], reason=problem[:300])
    if result.returncode != 0:
        audit.record("apply_failed", run_id, project=summary["project"])
        _mark_partial(run_dir, run_id, "apply failed")
        out = _tail(result)
        low = out.lower()
        resp = {"status": "error", "step": "apply", "output": out, "attempts": retries + 1}
        if retry_blocked:
            resp["retry_note"] = "The error looked temporary, but the retry could not run: " + retry_blocked
        elif retries:
            resp["retry_note"] = f"The deploy was tried {retries + 1} times and failed with the same kind of error each time."
        if "cannot modify allocated ranges" in low:
            resp["hint"] = ("Google still holds a private-services connection from an earlier VPC with the same name. "
                            "Delete this run, then design again: the new design uses a unique VPC name.")
        elif adopt_problem:
            resp["hint"] = ("A resource with this name was left in the sandbox by an earlier run. The platform imported it, but "
                            "it differs from this design, so adopting it would change more than you approved: " + adopt_problem
                            + " Delete this run, then design again; new designs use unique names.")
        elif "alreadyexists" in low or "already exists" in low:
            resp["hint"] = ("A resource with this name already exists outside this run's state (Cloud KMS key rings "
                            "can never be deleted). Design again so the names are unique, or import the resource.")
        return resp
    (run_dir / "APPLY_FAILED.json").unlink(missing_ok=True)
    (run_dir / "APPLYING.json").unlink(missing_ok=True)
    (run_dir / "APPLIED.json").write_text(
        json.dumps({"run_id": run_id, "project": summary["project"],
                    "applied_at": datetime.now(timezone.utc).isoformat()}, indent=2), encoding="utf-8")
    audit.record("applied", run_id, project=summary["project"], resources=summary["resources"]["total"],
                 replanned=bool(replanned))
    out = {"status": "applied", "project": summary["project"], "resources": summary["resources"]["total"],
           "output": _tail(result, 1500), "reminder": f"destroy when finished: python -m scripts.teardown {run_id}"}
    if adopted:
        out["note"] = (f"{len(adopted)} resource(s) with the same name already existed in the sandbox, so they were adopted into "
                       f"this run instead of failing: {', '.join(adopted)}. Deleting this run deletes them too.")
    elif retries:
        out["note"] = f"Google was briefly out of sync after creating a resource, so the deploy was retried {retries} time(s) and then succeeded."
    elif replanned:
        out["note"] = (f"The saved plan was stale, so it was planned again inside the approved scope: "
                       f"{replanned['to_create']} to create, {replanned['already_done']} already existed or were done.")
    return out
