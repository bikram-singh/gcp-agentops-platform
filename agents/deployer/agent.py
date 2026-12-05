from google.adk.agents import Agent

from agents.common.config import LLM
from .prompts import APPLIER_INSTRUCTION, PLANNER_INSTRUCTION
from .tools import apply_plan, plan_terraform

deployer_planner = Agent(
    name="deployer_planner",
    model=LLM,
    description="Creates a saved Terraform plan for the sandbox and checks it against the deploy guard. Never applies.",
    instruction=PLANNER_INSTRUCTION,
    tools=[plan_terraform],
    output_key="deploy_plan",
)

deployer_applier = Agent(
    name="deployer_applier",
    model=LLM,
    description="Applies a saved plan to the sandbox, only after a human approved it.",
    instruction=APPLIER_INSTRUCTION,
    tools=[apply_plan],
    output_key="deploy_result",
)

root_agent = deployer_planner
