"""Shared settings for all AgentOps agents."""
import os

from dotenv import load_dotenv

load_dotenv()  # so AGENTOPS_MODEL etc. in .env take effect before they are read below

MODEL = os.getenv("AGENTOPS_MODEL", "gemini-3.8-flash")


def _llm():
    """The model with automatic retries: Vertex AI answers 429 (rate limit) or 503 now and then, and a short wait fixes it."""
    from google.adk.models.google_llm import Gemini
    from google.genai import types

    return Gemini(model=MODEL, retry_options=types.HttpRetryOptions(
        attempts=6, initial_delay=4.0, max_delay=60.0, exp_base=2.0, http_status_codes=[429, 500, 503, 504]))


LLM = _llm()
DEFAULT_REGION = "asia-south1"  # where the *generated infrastructure* is deployed
OUTPUT_DIR = os.getenv("AGENTOPS_OUTPUT_DIR", "output")
