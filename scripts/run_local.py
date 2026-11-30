"""Run the orchestrator locally.  Usage:  python -m scripts.run_local "private GKE cluster with Cloud SQL"
Requires Vertex AI access via ADC (see .env.example)."""
import asyncio
import sys

from dotenv import load_dotenv
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from agents.orchestrator.agent import root_agent

APP, USER, SESSION = "gcp-agentops-platform", "local-user", "s1"


async def main(request: str) -> None:
    load_dotenv()
    sessions = InMemorySessionService()
    await sessions.create_session(app_name=APP, user_id=USER, session_id=SESSION)
    runner = Runner(agent=root_agent, app_name=APP, session_service=sessions)
    msg = types.Content(role="user", parts=[types.Part(text=request)])
    async for event in runner.run_async(user_id=USER, session_id=SESSION, new_message=msg):
        if event.content and event.content.parts:
            text = "".join(p.text or "" for p in event.content.parts)
            if text.strip():
                print(f"\n--- {event.author} ---\n{text}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit('Usage: python -m scripts.run_local "your infrastructure request"')
    asyncio.run(main(" ".join(sys.argv[1:])))
