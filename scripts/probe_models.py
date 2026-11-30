"""Probe which Gemini models this project can call on Vertex AI (plain vs tool requests).
Usage:  python -m scripts.probe_models
Makes ~10 tiny calls (a few cents at most)."""
import os

from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()
PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "gcp-agentops-platform")
LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "global")
MODELS = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]

USE_VERTEX = os.getenv('GOOGLE_GENAI_USE_VERTEXAI', 'TRUE').upper() in ('TRUE', '1')
if USE_VERTEX:
    client = genai.Client(vertexai=True, project=PROJECT, location=LOCATION)
else:
    client = genai.Client(api_key=os.environ['GOOGLE_API_KEY'])
tool = types.Tool(function_declarations=[types.FunctionDeclaration(
    name="ping", description="Returns pong.",
    parameters=types.Schema(type="OBJECT", properties={"text": types.Schema(type="STRING")}),
)])


def attempt(model: str, label: str, config=None) -> None:
    try:
        client.models.generate_content(model=model, contents="Reply with the word OK.", config=config)
        print(f"  {label:<10} OK")
    except Exception as exc:  # noqa: BLE001 - diagnostic script
        code = getattr(exc, "code", "?")
        msg = str(getattr(exc, "message", exc)).replace("\n", " ")[:110]
        print(f"  {label:<10} FAIL {code}: {msg}")


print(f"mode={'vertex' if USE_VERTEX else 'api-key'} project={PROJECT} location={LOCATION}")
for m in MODELS:
    print(m)
    attempt(m, "plain #1")
    attempt(m, "plain #2")
    attempt(m, "with tool", types.GenerateContentConfig(tools=[tool]))

