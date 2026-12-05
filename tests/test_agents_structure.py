from agents.architect.agent import architect_agent
from agents.orchestrator.agent import root_agent as orchestrator
from agents.terraform_generator.agent import terraform_generator_agent


def test_orchestrator_order():
    assert [a.name for a in orchestrator.sub_agents] == ["architect", "build_and_review", "finops", "deployer_planner"]


def test_state_passing_keys():
    assert architect_agent.output_key == "design"
    assert "{design}" in terraform_generator_agent.instruction


def test_generator_has_no_apply_tools():
    names = {t.__name__ for t in terraform_generator_agent.tools}
    assert names == {"write_terraform_files", "validate_terraform"}


def test_generator_prompt_has_no_accidental_state_variables():
    """ADK treats {name} in an instruction as a session variable; a stray one raises KeyError at run time."""
    import re

    from agents.terraform_generator.prompts import GENERATOR_INSTRUCTION

    found = {m.group().strip("{}").strip().removesuffix("?") for m in re.finditer(r"\{+[^{}]*\}+", GENERATOR_INSTRUCTION)
             if m.group().strip("{}").strip().removesuffix("?").isidentifier()}
    assert found == {"design", "terraform_result", "security_review"}


def test_every_agent_uses_the_retrying_model():
    from agents.architect.agent import architect_agent
    from agents.common.config import LLM
    from agents.finops.agent import finops_agent

    assert 429 in LLM.retry_options.http_status_codes and LLM.retry_options.attempts >= 4
    assert architect_agent.model is LLM and finops_agent.model is LLM
