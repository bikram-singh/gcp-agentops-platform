from google.adk.agents import Agent

from agents.common.config import MODEL
from .prompts import FINOPS_INSTRUCTION
from .tools import estimate_cost

finops_agent = Agent(
    name="finops",
    model=MODEL,
    description="Estimates indicative monthly cost of the generated Terraform and suggests savings.",
    instruction=FINOPS_INSTRUCTION,
    tools=[estimate_cost],
    output_key="cost_estimate",
)

root_agent = finops_agent
