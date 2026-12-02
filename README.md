# GCP AgentOps Platform

Ask for infrastructure in plain English. A team of AI agents designs it, writes Terraform, reviews it for security, estimates cost,
and, only after a human approves, deploys it to a sandbox project and verifies it. GCP services only.

Built with **Claude Code** (CLAUDE.md, skills, hooks, subagents, plugin, MCP) as the development toolkit and **Google ADK**
agents on **Vertex AI (Gemini)** as the runtime.

```mermaid
flowchart LR
  U[Request in plain English] --> A[Architect]
  A --> G[Terraform generator]
  G --> S{Security reviewer}
  S -- FIX + findings --> G
  S -- PASS --> F[FinOps]
  F --> P[Deployer: plan + guard]
  P --> H[/Human approval: scripts.approve/]
  H --> D[Deployer: apply]
  D --> O[Observer: drift + project check]
  O --> L[(Audit: JSONL + BigQuery)]
  P --> L
  D --> L
```

## What makes it safe to run
- **Deterministic security rules** (not just an LLM opinion) with a fix loop of up to 3 attempts.
- **No code execution in generated Terraform:** no provisioners, modules, `data "external"`, non-GCP resources or other providers.
- **Deploy guard:** resource-type allowlist, create-only changes, no primitive IAM roles, cost cap, and every resource must land in the sandbox project.
- **Human-only approval** bound to a hash of the saved plan and the Terraform files; any change afterwards blocks the apply.
- **Sandbox only:** the Deployer refuses the platform project. Teardown is a human command.
- **Keyless CI:** GitHub Actions authenticates with Workload Identity Federation, restricted to this repo and `main`.

## Try it
```powershell
python -m venv .venv ; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # then set your project and model
pytest -q                      # offline, no cloud calls
python -m scripts.run_local "A private VPC network with one subnet in asia-south1"
python -m scripts.approve <run_id>
python -m scripts.deploy_local <run_id>
python -m scripts.teardown <run_id>
```
Sandbox setup: `docs/phase3-sandbox-setup.md`. Web UI: `docs/phase4-ui.md`. Hosted UI on Cloud Run behind IAP with a custom domain: `docs/hosting.md`. Platform Terraform: `platform/README.md`.

## Web UI
A guided page: **Design** (Architect, Terraform, Security review, FinOps) then **Plan**, **Approve** (you type the run id) and **Deploy**,
with a separate **Delete resources** tab. It runs on Cloud Run behind a load balancer with Identity-Aware Proxy, on your own domain.
Every action is audited with the signed-in user's email, and deploys only ever go to the sandbox project.

## Safety behaviours
- Plan guard: allowlisted resource types and API names, create-only, sandbox project only, no primitive roles, cost cap.
- Read-only data lookups are allowed; other data sources are refused.
- If a saved plan goes stale (for example after a partial apply), the Deployer plans again and applies only if the new plan is
  inside what you approved; anything new needs a fresh approval.
- Name clashes ("already exists") stop with a clear hint; the platform never imports resources it did not create.

## Documents
- `docs/HLD.md` high-level design, `docs/LLD.md` low-level design, `docs/PLAN.md` build plan.

## Known limits
- Costs come from an indicative assumption table (`policies/cost_assumptions.yaml`), not live pricing.
- PASS means the review rules passed, not that `apply` will succeed (for example, Cloud SQL with a customer-managed key needs extra key access grants that the generator may omit).
- The rule set covers a defined list of patterns; it is not a replacement for a full policy engine.
