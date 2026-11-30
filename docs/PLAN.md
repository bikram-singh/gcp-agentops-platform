# Plan (target 20-22 days, MVP first)

| Phase | Scope | Days |
|---|---|---|
| 0 | Claude Code kit: CLAUDE.md, skills, hooks, subagents, repo scaffold, budget/quota checklist | 1-2 |
| 1 | Orchestrator, Architect, Terraform generator (ADK + Gemini), local run | 3-4 |
| 2 | Security reviewer, FinOps, review-and-fix loop | 3-4 |
| 3 | Deployer, Observer, Cloud Build, WIF, approval step, BigQuery audit | 3-4 |
| 4 | Agent Engine, Cloud Run UI behind IAP, platform Terraform + GitHub Actions | 3-4 |
| 5 | Plugin packaging, HLD/LLD, README, Medium article, demo video | 3-4 |
Buffer: days 19-22.

MVP cut (publishable article 1): Orchestrator + Architect + Generator + Security reviewer, plan-only (no apply).
Part 2: FinOps, Deployer, Observer, real deploy.

## Agents
| Agent | Job | GCP services |
|---|---|---|
| orchestrator | routes request, holds run state | Agent Engine, Gemini, Firestore |
| architect | request -> design | Gemini, Cloud Asset Inventory |
| terraform_generator | design -> Terraform | Artifact Registry, GCS state |
| security_reviewer | policy check, PASS/FIX | Org Policy, SCC (standard), KMS, VPC-SC, Cloud Armor |
| finops | cost estimate + savings | Billing export (BigQuery), Recommender |
| deployer | plan/apply after approval | Cloud Build, Cloud Deploy, WIF |
| observer | post-deploy checks, audit | Logging, Monitoring, Pub/Sub, BigQuery |

## Claude Code layers
CLAUDE.md (rules) | skills (5) | hooks (block destructive, fmt/validate, scan on stop) | subagents (4) | plugin `gcp-agentops` | MCP (GitHub; add Google data MCP tools in Phase 3)
