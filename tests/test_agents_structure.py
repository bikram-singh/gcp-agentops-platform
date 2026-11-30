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
