"""Run the deploy pipeline (apply, then observe) for an approved run.  Usage: python -m scripts.deploy_local <run_id>"""
import asyncio
import sys

from dotenv import load_dotenv
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from agents.orchestrator.deploy import deploy_agent

APP, USER, SESSION = "gcp-agentops-platform", "local-user", "deploy"


async def main(run_id: str) -> None:
    load_dotenv()
    sessions = InMemorySessionService()
    await sessions.create_session(app_name=APP, user_id=USER, session_id=SESSION)
    runner = Runner(agent=deploy_agent, app_name=APP, session_service=sessions)
    msg = types.Content(role="user", parts=[types.Part(text=f"Deploy run_id {run_id}")])
    async for event in runner.run_async(user_id=USER, session_id=SESSION, new_message=msg):
        if event.content and event.content.parts:
            text = "".join(p.text or "" for p in event.content.parts)
            if text.strip():
                print(f"\n--- {event.author} ---\n{text}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m scripts.deploy_local <run_id>")
    asyncio.run(main(sys.argv[1]))
