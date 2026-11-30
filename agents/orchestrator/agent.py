"""Orchestrator (Phase 1): request -> Architect -> Terraform generator.

Later phases insert security_reviewer (with a fix loop), finops, a human approval step,
deployer and observer. SequentialAgent passes data through session state (output_key).
"""
from google.adk.agents import SequentialAgent

from agents.architect.agent import architect_agent
from agents.terraform_generator.agent import terraform_generator_agent

root_agent = SequentialAgent(
    name="orchestrator",
    description="GCP AgentOps pipeline: design then generate Terraform (plan-only in Phase 1).",
    sub_agents=[architect_agent, terraform_generator_agent],
)
