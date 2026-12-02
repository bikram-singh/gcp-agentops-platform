"""Token usage and approximate USD cost of the agents' model calls.

Read from the usage metadata ADK puts on each event. Thinking tokens are billed as output. The prices come from
policies/model_prices.yaml, so they are an estimate you can verify, not a bill.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import yaml

PRICES = Path(__file__).resolve().parents[2] / "policies" / "model_prices.yaml"


def price(model: str, on: date | None = None) -> dict:
    data = yaml.safe_load(PRICES.read_text(encoding="utf-8"))
    on = on or date.today()
    entries = data.get("models", {}).get(model)
    if not entries:
        return data["default"]
    for e in entries:
        if "until" not in e or date.fromisoformat(str(e["until"])) >= on:
            return e
    return entries[-1]


class Meter:
    def __init__(self, model: str):
        self.model = model
        self.prompt = 0
        self.output = 0
        self.calls = 0
        self.by_agent: dict[str, int] = {}

    def add(self, event) -> None:
        meta = getattr(event, "usage_metadata", None)
        if meta is None:
            return
        p = int(getattr(meta, "prompt_token_count", 0) or 0)
        o = int(getattr(meta, "candidates_token_count", 0) or 0) + int(getattr(meta, "thoughts_token_count", 0) or 0)
        if not (p or o):
            return
        self.prompt += p
        self.output += o
        self.calls += 1
        agent = getattr(event, "author", None) or "?"
        self.by_agent[agent] = self.by_agent.get(agent, 0) + p + o

    def summary(self) -> dict:
        pr = price(self.model)
        mult = float(os.getenv("AGENTOPS_PRICE_MULTIPLIER", "1") or 1)
        usd = (self.prompt * pr["input"] + self.output * pr["output"]) / 1_000_000 * mult
        return {"model": self.model, "calls": self.calls, "prompt_tokens": self.prompt, "output_tokens": self.output,
                "total_tokens": self.prompt + self.output, "usd": round(usd, 4), "by_agent": dict(self.by_agent)}
