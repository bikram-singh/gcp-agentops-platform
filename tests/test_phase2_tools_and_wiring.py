from types import SimpleNamespace

import pytest

from agents.finops import tools as finops_tools
from agents.orchestrator.agent import build_and_review, root_agent
from agents.security_reviewer import tools as sec_tools
from agents.security_reviewer.agent import security_reviewer_agent
from agents.terraform_generator.agent import terraform_generator_agent
from tests.test_security_rules import BAD, GOOD


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(sec_tools.config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(finops_tools.config, "OUTPUT_DIR", str(tmp_path))
    return tmp_path


def ctx():
    return SimpleNamespace(actions=SimpleNamespace(escalate=False))


def put(out, run_id, text):
    d = out / run_id
    d.mkdir()
    (d / "main.tf").write_text(text)


def test_pass_escalates_to_exit_loop(out):
    put(out, "ok-run", GOOD)
    c = ctx()
    assert sec_tools.review_terraform("ok-run", c)["verdict"] == "PASS"
    assert c.actions.escalate is True


def test_fix_keeps_looping(out):
    put(out, "bad-run", BAD)
    c = ctx()
    assert sec_tools.review_terraform("bad-run", c)["verdict"] == "FIX"
    assert c.actions.escalate is False


@pytest.mark.parametrize("rid", ["../x", "", "missing"])
def test_reviewer_rejects_bad_or_missing_run(out, rid):
    c = ctx()
    assert sec_tools.review_terraform(rid, c)["verdict"] == "FIX"
    assert c.actions.escalate is False


def test_cost_estimate_uses_tier_and_flags_unpriced(out):
    put(out, "c1", GOOD + '\nresource "google_something_new" "n" {\n name = "n"\n}\n')
    r = finops_tools.estimate_cost("c1")
    assert (r["total_low"], r["total_high"]) == (7 + 0, 12 + 15)
    assert "google_something_new.n" in r["unpriced"]
    assert "google_sql_database_instance.pg" in r["always_on"]
    assert "estimate" in r["disclaimer"].lower() or "indicative" in r["disclaimer"].lower()


def test_cost_estimate_errors(out):
    assert "error" in finops_tools.estimate_cost("../x")
    assert "error" in finops_tools.estimate_cost("nope")


def test_orchestrator_wiring():
    assert [a.name for a in root_agent.sub_agents] == ["architect", "build_and_review", "finops", "deployer_planner"]
    assert [a.name for a in build_and_review.sub_agents] == ["terraform_generator", "security_reviewer"]
    assert build_and_review.max_iterations == 3


def test_feedback_vars_are_optional_in_generator():
    assert "{security_review?}" in terraform_generator_agent.instruction
    assert "{terraform_result?}" in terraform_generator_agent.instruction


def test_reviewer_has_only_the_review_tool():
    assert {t.__name__ for t in security_reviewer_agent.tools} == {"review_terraform"}
