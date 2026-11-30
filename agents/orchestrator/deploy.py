"""Deploy pipeline: runs only after a human approved the plan (see agents/deployer/approval.py)."""
from google.adk.agents import SequentialAgent

from agents.deployer.agent import deployer_applier
from agents.observer.agent import observer_agent

deploy_agent = SequentialAgent(
    name="deploy_pipeline",
    description="Apply the approved plan to the sandbox, then verify it and write the audit record.",
    sub_agents=[deployer_applier, observer_agent],
)
