"""Shared settings for all AgentOps agents."""
import os

from dotenv import load_dotenv

load_dotenv()  # so AGENTOPS_MODEL etc. in .env take effect before they are read below

MODEL = os.getenv("AGENTOPS_MODEL", "gemini-3.8-flash")
DEFAULT_REGION = "asia-south1"  # where the *generated infrastructure* is deployed
OUTPUT_DIR = os.getenv("AGENTOPS_OUTPUT_DIR", "output")
