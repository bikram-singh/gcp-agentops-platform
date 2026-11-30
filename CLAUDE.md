# GCP AgentOps Platform

Self-service "ask for infrastructure in plain English" platform. Seven ADK agents (Gemini on Vertex AI)
design, generate, review, cost, approve, deploy and verify GCP infrastructure. GCP services only.
Project name and project ID: `gcp-agentops-platform` (ID must be globally unique; if taken, append a suffix and update `platform/variables.tf`).

## Repo map
- `agents/<name>/`  one ADK agent per folder (orchestrator, architect, terraform_generator, security_reviewer, finops, deployer, observer); tests live in `tests/`
- `platform/`       Terraform for the platform itself (service accounts, Artifact Registry, BigQuery audit, GitHub WIF); applied by a human
- `ui/`             FastAPI design-only web UI (Cloud Run); `Dockerfile` builds it
- `scripts/`        run_local, approve, deploy_local, teardown (human-run steps), probe_models
- `policies/`       guardrail rules the security reviewer enforces (org policy, VPC-SC, KMS, no public IPs)
- `docs/`           PLAN.md, HLD, LLD, day-1 checklist
- `.claude/`        skills, hooks, subagents (this toolkit); `plugin/` packages them as `gcp-agentops`

## Rules
- Cloud: GCP only. No AWS/Azure resources, modules or SDKs.
- Region default: `asia-south1`. Never hardcode project IDs; use variables.
- Terraform: one module per service under `infra/modules/<service>`; snake_case names; every resource labelled `app=agentops`, `env`, `owner`; remote state in GCS; no inline secrets (Secret Manager only).
- Security defaults: private IPs, CMEK where supported, least-privilege service accounts, Workload Identity Federation (no JSON keys).
- Python: 3.11+, Google ADK, type hints, `pytest`; each agent exposes a single `root_agent` and has tests under `agents/<name>/tests/`.
- Models: Gemini Flash by default (cost); Pro only where reasoning demands it.
- Agent-generated Terraform is applied only by the Deployer after a human runs `scripts.approve`, and only to the sandbox project (`AGENTOPS_SANDBOX_PROJECT`), never the platform project. Destroy is a human command (`scripts.teardown`). The `platform/` Terraform is applied by a human.
- Never commit `.env`, `output/`, `API_Key.txt`, `*.tfstate*` or `tfplan`.
- Cost: every deploy test must be destroyed the same day. Budget alerts at $50/$100/$200.

## Test expectations
- `terraform fmt -check` and `terraform validate` pass; Checkov/tfsec clean (or documented exceptions).
- `pytest` passes (offline, no cloud calls) before every commit.
- Security reviewer returns PASS before FinOps or Deployer run.

## Workflow
Plan with the `terraform-planner` subagent, implement, then run `code-reviewer` and `security-auditor` before committing.
