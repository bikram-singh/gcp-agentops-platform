from google.adk.agents import Agent

from agents.common.config import MODEL
from .prompts import GENERATOR_INSTRUCTION
from .tools import validate_terraform, write_terraform_files

terraform_generator_agent = Agent(
    name="terraform_generator",
    model=MODEL,
    description="Generates and validates Terraform for the Architect's design. Never applies.",
    instruction=GENERATOR_INSTRUCTION,
    tools=[write_terraform_files, validate_terraform],
    output_key="terraform_result",
)

root_agent = terraform_generator_agent
