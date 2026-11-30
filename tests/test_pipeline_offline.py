"""End-to-end run of the orchestrator with a scripted fake model (no cloud calls).

Attempt 1 writes insecure Terraform -> reviewer says FIX -> attempt 2 writes a secure version ->
reviewer says PASS -> loop exits -> FinOps prices it. Proves the loop, state passing and escalation.
"""
import asyncio

import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from agents.finops import tools as finops_tools
from agents.orchestrator import agent as orch
from agents.security_reviewer import tools as sec_tools
from agents.terraform_generator import tools as gen_tools
from tests.test_security_rules import BAD, GOOD


class Scripted(BaseLlm):
    model: str = "scripted"
    script: list = []
    seen_instructions: list = []

    async def generate_content_async(self, llm_request, stream=False):
        self.seen_instructions.append(str(llm_request.config.system_instruction))
        kind, *rest = self.script.pop(0)
        if kind == "text":
            part = types.Part(text=rest[0])
        else:
            part = types.Part(function_call=types.FunctionCall(name=rest[0], args=rest[1]))
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


def fake(script):
    return Scripted(script=list(script), seen_instructions=[])


@pytest.fixture
def wired(tmp_path, monkeypatch):
    for mod in (gen_tools, sec_tools.config, finops_tools.config):
        monkeypatch.setattr(mod, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(gen_tools.shutil, "which", lambda _: None)  # skip real terraform
    agents = {
        "architect": orch.architect_agent,
        "gen": orch.terraform_generator_agent,
        "rev": orch.security_reviewer_agent,
        "fin": orch.finops_agent,
    }
    originals = {k: a.model for k, a in agents.items()}
    models = {
        "architect": fake([("text", '{"summary": "private run + sql"}')]),
        "gen": fake([
            ("call", "write_terraform_files", {"run_id": "demo", "files": {"main.tf": BAD}}),
            ("call", "validate_terraform", {"run_id": "demo"}),
            ("text", "run_id demo attempt 1"),
            ("call", "write_terraform_files", {"run_id": "demo", "files": {"main.tf": GOOD}}),
            ("call", "validate_terraform", {"run_id": "demo"}),
            ("text", "run_id demo attempt 2"),
        ]),
        "rev": fake([
            ("call", "review_terraform", {"run_id": "demo"}), ("text", "VERDICT: FIX"),
            ("call", "review_terraform", {"run_id": "demo"}), ("text", "VERDICT: PASS"),
        ]),
        "fin": fake([("call", "estimate_cost", {"run_id": "demo"}), ("text", "about USD 7-27 per month (estimate)")]),
    }
    for k, a in agents.items():
        a.model = models[k]
    yield models
    for k, a in agents.items():
        a.model = originals[k]


def run_pipeline():
    async def go():
        sessions = InMemorySessionService()
        await sessions.create_session(app_name="t", user_id="u", session_id="s")
        runner = Runner(agent=orch.root_agent, app_name="t", session_service=sessions)
        msg = types.Content(role="user", parts=[types.Part(text="private cloud run with sql")])
        authors = []
        async for ev in runner.run_async(user_id="u", session_id="s", new_message=msg):
            if ev.content and ev.content.parts and any(p.text for p in ev.content.parts):
                authors.append(ev.author)
        session = await sessions.get_session(app_name="t", user_id="u", session_id="s")
        return authors, session.state
    return asyncio.run(go())


def test_fix_loop_then_pass_then_finops(wired, tmp_path):
    authors, state = run_pipeline()
    assert authors == ["architect", "terraform_generator", "security_reviewer",
                       "terraform_generator", "security_reviewer", "finops"]
    assert "VERDICT: PASS" in state["security_review"]
    assert "attempt 2" in state["terraform_result"]
    assert "estimate" in state["cost_estimate"]
    assert (tmp_path / "demo" / "main.tf").read_text() == GOOD  # second attempt overwrote the first
    # attempt 2 saw attempt 1's feedback injected into its instructions
    assert any("VERDICT: FIX" in s for s in wired["gen"].seen_instructions)
