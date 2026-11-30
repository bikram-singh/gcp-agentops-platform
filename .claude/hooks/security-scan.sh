#!/usr/bin/env bash
# Stop: scan IaC with checkov if installed, then optionally notify (Pub/Sub topic via AGENTOPS_NOTIFY_TOPIC).
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
if command -v checkov >/dev/null && ls infra/*/*.tf >/dev/null 2>&1; then
  checkov -d infra --quiet --compact >/tmp/checkov.out 2>&1 || echo "Checkov found issues, see /tmp/checkov.out" >&2
fi
if [ -n "$AGENTOPS_NOTIFY_TOPIC" ] && command -v gcloud >/dev/null; then
  gcloud pubsub topics publish "$AGENTOPS_NOTIFY_TOPIC" --message="Claude Code session finished in gcp-agentops-platform" >/dev/null 2>&1
fi
exit 0
