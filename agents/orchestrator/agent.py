"""Orchestrator (Phase 2).

request -> Architect -> [Terraform generator -> Security reviewer] x up to 3 (stops on PASS) -> FinOps

Phase 3 adds the human approval step, Deployer and Observer. Data moves between agents through
session state (each agent's output_key).
"""
from google.adk.agents import LoopAgent, SequentialAgent

from agents.architect.agent import architect_agent
from agents.finops.agent import finops_agent
from agents.security_reviewer.agent import security_reviewer_agent
from agents.terraform_generator.agent import terraform_generator_agent

build_and_review = LoopAgent(
    name="build_and_review",
    description="Generate Terraform, review it, and retry with feedback until the review passes.",
    sub_agents=[terraform_generator_agent, security_reviewer_agent],
    max_iterations=3,
)

root_agent = SequentialAgent(
    name="orchestrator",
    description="GCP AgentOps pipeline: design, generate and review Terraform, estimate cost (plan-only).",
    sub_agents=[architect_agent, build_and_review, finops_agent],
)
