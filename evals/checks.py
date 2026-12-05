"""Deterministic checks for one evaluated design. No model calls: the same Terraform always gives the same answer."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from agents.deployer.guard import ALLOWED_APIS, ALLOWED_TYPES
from agents.finops.tools import estimate_cost
from agents.security_reviewer.rules import load_resources, review_directory

CASES = Path(__file__).with_name("cases.yaml")
DEFAULT_MAX_COST = 100.0
DEFAULT_MAX_TOKENS = 600_000  # two review-and-fix rounds on a hard case can pass 400k; a runaway loop is far beyond this
# Only quoted names count as API names; a URL such as https://${var.region}-run.googleapis.com/... is not one.
_API = re.compile(r'"([a-z0-9]+\.googleapis\.com)"')
_LINE_COMMENT = re.compile(r"(?m)^[ \t]*(?:#|//).*$")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)


def load_cases() -> list[dict]:
    return yaml.safe_load(CASES.read_text(encoding="utf-8"))["cases"]


def _text(directory: Path) -> str:
    """All Terraform text with comments removed, so a note like "# no access_config" is not mistaken for code."""
    raw = "\n".join(p.read_text(encoding="utf-8") for p in sorted(directory.glob("*.tf")))
    return _BLOCK_COMMENT.sub("", _LINE_COMMENT.sub("", raw))


def check_design(case: dict, directory: Path, tokens: int | None = None) -> dict:
    """Return {"passed": bool, "failures": [...], "facts": {...}} for the Terraform in `directory`."""
    failures: list[str] = []
    text = _text(directory)
    if not text.strip():
        return {"passed": False, "failures": ["no Terraform files were written"], "facts": {}}
    resources, parse_errors = load_resources(directory)
    types = {r.type for r in resources}
    failures += [f"parse error: {e}" for e in parse_errors]

    for t in sorted(types - ALLOWED_TYPES):
        failures.append(f"type {t} is not deployable on this platform")
    for api in sorted(set(_API.findall(text)) - ALLOWED_APIS):
        failures.append(f"unknown API name {api}")
    if re.search(r"deletion_protection\s*=\s*true", text):
        failures.append("deletion_protection = true would block teardown")

    for t in case.get("must_have_types", []):
        if t not in types:
            failures.append(f"missing resource type {t}")
    for t in case.get("must_not_have_types", []):
        if t in types:
            failures.append(f"must not contain resource type {t}")
    for s in case.get("must_contain", []):
        if s not in text:
            failures.append(f"missing text {s!r}")
    for s in case.get("must_not_contain", []):
        if s in text:
            failures.append(f"must not contain {s!r}")
    for rx in case.get("must_not_match", []):
        if re.search(rx, text):
            failures.append(f"must not match /{rx}/")
    for rx in case.get("must_match", []):
        if not re.search(rx, text):
            failures.append(f"no match for /{rx}/")

    review = review_directory(directory)
    if review["verdict"] != "PASS":
        fails = [f"{f['rule']} {f['resource']}" for f in review["findings"] if f["severity"] == "FAIL"]
        failures.append("security review verdict FIX: " + ", ".join(fails[:5]))

    cost = estimate_cost(directory.name)
    high = cost.get("total_high")
    if high is None:
        failures.append("could not estimate cost")
    elif high > case.get("max_cost", DEFAULT_MAX_COST):
        failures.append(f"cost up to USD {high:g} a month is over the case limit {case.get('max_cost', DEFAULT_MAX_COST):g}")
    if cost.get("unpriced"):
        failures.append("unpriced resources: " + ", ".join(cost["unpriced"]))

    limit = case.get("max_tokens", DEFAULT_MAX_TOKENS)
    if tokens is not None and tokens > limit:
        failures.append(f"used {tokens} tokens, over the limit {limit}")

    return {"passed": not failures, "failures": failures,
            "facts": {"types": sorted(types), "verdict": review["verdict"], "cost_high": high,
                      "checkov_failed": (review.get("checkov") or {}).get("failed"), "tokens": tokens}}
