from google.adk.agents import Agent

from agents.common.config import MODEL
from .prompts import OBSERVER_INSTRUCTION
from .tools import check_deployment, write_audit

observer_agent = Agent(
    name="observer",
    model=MODEL,
    description="Verifies an applied deployment converged (no drift) and writes the audit record.",
    instruction=OBSERVER_INSTRUCTION,
    tools=[check_deployment, write_audit],
    output_key="observation",
)

root_agent = observer_agent
