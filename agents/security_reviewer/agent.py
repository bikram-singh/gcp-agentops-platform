from google.adk.agents import Agent

from agents.common.config import MODEL
from .prompts import REVIEWER_INSTRUCTION
from .tools import review_terraform

security_reviewer_agent = Agent(
    name="security_reviewer",
    model=MODEL,
    description="Reviews generated Terraform against GCP security rules; returns PASS or FIX.",
    instruction=REVIEWER_INSTRUCTION,
    tools=[review_terraform],
    output_key="security_review",
)

root_agent = security_reviewer_agent
