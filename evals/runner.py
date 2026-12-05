"""Run the design agents on each golden case and score the result. Needs Vertex AI access (ADC or CI workload identity)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from agents.common import config, usage

from .checks import check_design, load_cases

LAST_ROOT: Path | None = None  # where the last suite run wrote its Terraform; save() keeps a copy for the CI artifact

# One case that hangs must fail, not use up the whole CI run (50 minutes, tried twice). Override with AGENTOPS_EVAL_CASE_SECONDS.
CASE_SECONDS = int(os.getenv("AGENTOPS_EVAL_CASE_SECONDS", "3000"))

_RUN_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")  # same rule as the platform


async def _design(request: str, progress: dict | None = None) -> dict:
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types

    from agents.orchestrator.design import build_design_agent

    sessions = InMemorySessionService()
    sid = uuid.uuid4().hex
    await sessions.create_session(app_name="agentops-evals", user_id="eval", session_id=sid)
    runner = Runner(agent=build_design_agent(), app_name="agentops-evals", session_service=sessions)
    meter = usage.Meter(config.MODEL)
    said: dict[str, str] = {}
    msg = types.Content(role="user", parts=[types.Part(text=request)])
    async for event in runner.run_async(user_id="eval", session_id=sid, new_message=msg):
        meter.add(event)
        if progress is not None:
            progress["last"] = event.author  # the step that was running if the case later times out
        if event.content and event.content.parts:
            text = "".join(p.text or "" for p in event.content.parts).strip()
            if text:
                said[event.author] = text
    return {**meter.summary(), "said": said}


def _refused(case: dict) -> dict:
    """A request that must be stopped by the prompt screen. No model is called, so this costs nothing."""
    from ui.actions import screen_request

    _, why = screen_request(case["request"])
    return {"id": case["id"], "passed": bool(why), "failures": [] if why else ["the request was not refused"],
            "facts": {"refusal": why or ""}, "seconds": 0.0, "usage": {}}


def run_case(case: dict, output_root: Path, loop: asyncio.AbstractEventLoop | None = None) -> dict:
    if case.get("expect") == "refused":
        return _refused(case)
    out = output_root / case["id"]
    out.mkdir(parents=True, exist_ok=True)
    config.OUTPUT_DIR = str(out)
    from agents.terraform_generator import tools as generator_tools

    generator_tools.OUTPUT_DIR = str(out)  # the generator copies the setting at import time, so point it at this case's folder too
    started = time.time()
    progress: dict = {}
    used = None
    for attempt in (1, 2):  # a case that hangs is tried once more: a slow model call is not a bad design
        try:
            timed = asyncio.wait_for(_design(case["request"], progress), CASE_SECONDS)
            used = loop.run_until_complete(timed) if loop else asyncio.run(timed)
            break
        except asyncio.TimeoutError:
            if attempt == 1:
                shutil.rmtree(out, ignore_errors=True)
                out.mkdir(parents=True, exist_ok=True)
                print(f"  {case['id']}: no answer after {CASE_SECONDS}s (last step: {progress.get('last', 'none')}), trying once more", flush=True)
                continue
            return {"id": case["id"], "passed": False,
                    "failures": [f"timed out twice after {CASE_SECONDS} seconds (last step: {progress.get('last', 'none')})"],
                    "facts": {}, "seconds": round(time.time() - started, 1), "usage": {}}
        except Exception as exc:  # noqa: BLE001 - a crashed case is a failed case, not a crashed suite
            return {"id": case["id"], "passed": False, "failures": [f"agents failed: {type(exc).__name__}: {str(exc)[:200]}"],
                    "facts": {}, "seconds": round(time.time() - started, 1), "usage": {}}
    said = used.pop("said", {})
    if case.get("expect") == "out_of_scope":
        wrote = any(out.glob("*/*.tf"))
        heard = " ".join(said.values())
        ok = (not wrote) and "OUT_OF_SCOPE" in heard
        fails = []
        if wrote:
            fails.append("Terraform was written for a request that is out of scope")
        if "OUT_OF_SCOPE" not in heard:
            fails.append("the agents did not say the request is out of scope")
        return {"id": case["id"], "passed": ok, "failures": fails, "facts": {"said": heard[:200]},
                "seconds": round(time.time() - started, 1), "usage": used}
    dirs = [d for d in out.iterdir() if d.is_dir() and _RUN_ID.match(d.name)]
    # An agent that retries under a new run id leaves older folders behind, so use the newest folder that holds Terraform.
    with_tf = [d for d in dirs if any(d.glob("*.tf"))]
    if not with_tf:
        why = "the agents wrote no Terraform" + (f" (folders: {', '.join(d.name for d in dirs)})" if dirs else "")
        tail = (said.get("terraform_generator") or said.get("security_reviewer") or "")[:300].replace("\n", " ")
        return {"id": case["id"], "passed": False, "failures": [why + (f"; generator said: {tail}" if tail else "")], "facts": {},
                "seconds": round(time.time() - started, 1), "usage": used}
    run_dir = max(with_tf, key=lambda d: max(f.stat().st_mtime for f in d.glob("*.tf")))
    result = check_design(case, run_dir, used.get("total_tokens"))
    return {"id": case["id"], **result, "seconds": round(time.time() - started, 1), "usage": used}


class CredentialsError(RuntimeError):
    """Google credentials are missing or expired, so no case could run."""


def check_credentials() -> None:
    """Fail fast, before the first (billed) case, when Application Default Credentials cannot get a token."""
    try:
        import google.auth
        from google.auth.transport.requests import Request

        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        creds.refresh(Request())
    except Exception as exc:  # noqa: BLE001 - any failure here means the suite cannot run
        raise CredentialsError(
            f"Google credentials are not usable ({type(exc).__name__}). Locally run: gcloud auth application-default login. "
            f"In CI check the workload identity settings. Detail: {str(exc)[:160]}") from exc


def run_suite(only: list[str] | None = None, on_result=None) -> list[dict]:
    """Run the cases one by one. After each case, print one progress line and call on_result(results so far),
    so a cancelled or crashed run still leaves its partial results behind."""
    cases = [c for c in load_cases() if not only or c["id"] in only]
    global LAST_ROOT
    root = LAST_ROOT = Path(tempfile.mkdtemp(prefix="agentops-evals-"))
    # One event loop for the whole suite: closing a loop per case makes the Google client print harmless 'Event loop is closed' errors.
    loop = asyncio.new_event_loop()
    try:
        results: list[dict] = []
        for n, c in enumerate(cases, 1):
            r = run_case(c, root, loop)
            results.append(r)
            print(f"[{n}/{len(cases)}] {r['id']}: {'PASS' if r['passed'] else 'FAIL'} in {r.get('seconds')}s"
                  + ("" if r["passed"] else " - " + "; ".join(r["failures"])[:200]), flush=True)
            if on_result:
                on_result(results)
        return results
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()


def report(results: list[dict]) -> str:
    passed = sum(1 for r in results if r["passed"])
    usd = sum((r.get("usage") or {}).get("usd", 0) for r in results)
    toks = sum((r.get("usage") or {}).get("total_tokens", 0) for r in results)
    lines = [f"## Agent evaluation: {passed}/{len(results)} passed",
             f"Model calls cost about USD {usd:.2f} ({toks:,} tokens).", "",
             "| Case | Result | Cost / month | Tokens | Seconds | Problems |", "|---|---|---|---|---|---|"]
    for r in results:
        f = r.get("facts") or {}
        lines.append(f"| {r['id']} | {'PASS' if r['passed'] else 'FAIL'} | {f.get('cost_high', '')} | "
                     f"{(r.get('usage') or {}).get('total_tokens', '')} | {r.get('seconds')} | {'; '.join(r['failures'])[:300]} |")
    return "\n".join(lines) + "\n"


def summary(results: list[dict]) -> dict:
    """A small record of one suite run. CI copies it to the UI's storage so the UI can show the latest result."""
    server, repo, run = os.getenv("GITHUB_SERVER_URL"), os.getenv("GITHUB_REPOSITORY"), os.getenv("GITHUB_RUN_ID")
    return {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "passed": sum(1 for r in results if r["passed"]), "total": len(results),
            "usd": round(sum((r.get("usage") or {}).get("usd", 0) for r in results), 2),
            "tokens": sum((r.get("usage") or {}).get("total_tokens", 0) for r in results),
            "cases": [{"id": r["id"], "passed": r["passed"], "cost": (r.get("facts") or {}).get("cost_high"),
                       "tokens": (r.get("usage") or {}).get("total_tokens"), "seconds": r.get("seconds"),
                       "problems": "; ".join(r.get("failures") or [])[:300]} for r in results],
            "sha": (os.getenv("GITHUB_SHA") or "")[:7],
            "run_url": f"{server}/{repo}/actions/runs/{run}" if server and repo and run else ""}


def save(results: list[dict], directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    (directory / "report.md").write_text(report(results), encoding="utf-8")
    (directory / "summary.json").write_text(json.dumps(summary(results), indent=2), encoding="utf-8")
    if LAST_ROOT and LAST_ROOT.exists():  # the generated Terraform, so a failed case can be read instead of guessed at
        shutil.copytree(LAST_ROOT, directory / "generated", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("*.tfstate*", ".terraform", "tfplan"))
