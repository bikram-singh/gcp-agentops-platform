#!/usr/bin/env bash
# PostToolUse(Write|Edit): format and validate Terraform files after edits.
PY=$(command -v python || command -v python3) || { echo "python not found" >&2; exit 2; }
f=$("$PY" -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("file_path",""))')
case "$f" in
  *.tf|*.tfvars)
    command -v terraform >/dev/null || exit 0
    terraform fmt "$f" >/dev/null 2>&1
    d=$(dirname "$f")
    if [ -d "$d/.terraform" ]; then
      out=$(cd "$d" && terraform validate 2>&1) || { echo "terraform validate failed in $d:
$out" >&2; exit 2; }
    fi;;
esac
exit 0
