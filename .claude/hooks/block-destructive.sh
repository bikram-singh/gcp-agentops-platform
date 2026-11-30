#!/usr/bin/env bash
# PreToolUse(Bash): block destructive infra commands. Exit 2 = block, stderr is shown to Claude.
cmd=$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("command",""))')
patterns='terraform[[:space:]]+(destroy|apply)|rm[[:space:]]+-rf[[:space:]]+/|gcloud[[:space:]].*(delete|projects[[:space:]]+delete)|gcloud[[:space:]]+organizations|gsutil[[:space:]]+rm[[:space:]]+-r|bq[[:space:]]+rm|--quiet.*delete'
if echo "$cmd" | grep -Eq "$patterns"; then
  echo "BLOCKED by AgentOps guardrail: '$cmd'. Destructive/apply commands only run via the Deployer flow with explicit user approval." >&2
  exit 2
fi
exit 0
