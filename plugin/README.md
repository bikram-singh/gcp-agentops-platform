# gcp-agentops plugin

Packages the Claude Code toolkit used to build the GCP AgentOps Platform.

| Part | What it gives you |
|---|---|
| Skills (5) | adk-agent-scaffold, terraform-gcp-module, gcp-cost-check, cloud-armor-policy, vpc-sc-perimeter |
| Subagents (4) | code-reviewer, security-auditor, terraform-planner, doc-writer |
| Hooks (3) | block destructive shell commands, format and validate Terraform on edit, security scan on stop |
| MCP | GitHub |

## Install
```
/plugin marketplace add bikram-singh/gcp-agentops-platform
/plugin install gcp-agentops@gcp-agentops-marketplace
```
Test locally without installing: `claude --plugin-dir ./plugin`

The hooks need Bash (Git Bash on Windows), and the Terraform and Checkov hooks skip quietly when those tools are missing.
