#!/usr/bin/env bash
# PreToolUse(Bash): block destructive infra commands. Exit 2 = block, stderr is shown to Claude.
PY=$(command -v python || command -v python3) || { echo "python not found" >&2; exit 2; }
cmd=$("$PY" -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("command",""))')
if [ -z "$cmd" ]; then
  echo "BLOCKED by AgentOps guardrail: empty command string (fail closed)." >&2
  exit 2
fi
patterns='terraform[[:space:]]+(destroy|apply)|rm[[:space:]]+-rf[[:space:]]+/|gcloud[[:space:]].*(delete|projects[[:space:]]+delete)|gcloud[[:space:]]+organizations|gsutil[[:space:]]+rm[[:space:]]+-r|bq[[:space:]]+rm|--quiet.*delete'
if echo "$cmd" | grep -Eq "$patterns"; then
  echo "BLOCKED by AgentOps guardrail: '$cmd'. Destructive/apply commands only run via the Deployer flow with explicit user approval." >&2
  exit 2
fi
exit 0
