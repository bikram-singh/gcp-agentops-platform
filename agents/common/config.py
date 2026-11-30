"""Shared settings for all AgentOps agents."""
import os

MODEL = os.getenv("AGENTOPS_MODEL", "gemini-3.8-flash")
DEFAULT_REGION = "asia-south1"  # where the *generated infrastructure* is deployed
OUTPUT_DIR = os.getenv("AGENTOPS_OUTPUT_DIR", "output")
