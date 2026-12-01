"""Design-only pipeline for the UI: request -> Architect -> [Terraform generator -> Security reviewer] x up to 3 -> FinOps.

It stops before planning. The Plan step is a separate click (a plain function call, no model involved), so you can look
at the design and the cost first. The CLI keeps using agents/orchestrator/agent.py (design + plan in one go).

An ADK agent can have only one parent, so this builds fresh clones of the shared agents on every call.
"""
from google.adk.agents import SequentialAgent

from agents.architect.agent import architect_agent
from agents.finops.agent import finops_agent
from agents.orchestrator.agent import build_and_review


def build_design_agent() -> SequentialAgent:
    return SequentialAgent(
        name="design_pipeline",
        description="Design, generate and review Terraform, and cost it. Never plans or deploys.",
        sub_agents=[architect_agent.clone(), build_and_review.clone(), finops_agent.clone()],
    )
