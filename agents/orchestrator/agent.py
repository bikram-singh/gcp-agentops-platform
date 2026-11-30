"""Orchestrator (Phase 3), plan pipeline.

request -> Architect -> [Terraform generator -> Security reviewer] x up to 3 (stops on PASS)
        -> FinOps -> Deployer (PLAN only, guard checks)

It stops there. A human approves with `python -m scripts.approve <run_id>`, then the deploy
pipeline (orchestrator/deploy.py: apply, then observe) runs via `python -m scripts.deploy_local <run_id>`.
"""
from google.adk.agents import LoopAgent, SequentialAgent

from agents.architect.agent import architect_agent
from agents.deployer.agent import deployer_planner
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
    description="GCP AgentOps plan pipeline: design, generate and review Terraform, cost it, plan it. Never deploys.",
    sub_agents=[architect_agent, build_and_review, finops_agent, deployer_planner],
)
