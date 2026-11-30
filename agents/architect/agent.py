from google.adk.agents import Agent

from agents.common.config import MODEL
from .prompts import ARCHITECT_INSTRUCTION

architect_agent = Agent(
    name="architect",
    model=MODEL,
    description="Turns a plain-English infrastructure request into a secure GCP design (JSON).",
    instruction=ARCHITECT_INSTRUCTION,
    output_key="design",  # stored in session state for the next agent
)

root_agent = architect_agent
