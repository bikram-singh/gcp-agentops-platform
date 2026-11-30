# High-Level Design

## Goal
Self-service infrastructure requests with guardrails: a plain-English request becomes reviewed, costed, human-approved and verified GCP infrastructure,
with a full audit trail.

## Components
| Component | Role | Runs on |
|---|---|---|
| Architect agent | Turns the request into a structured design (resources, APIs, IAM, network, assumptions) | Vertex AI (Gemini) |
| Terraform generator | Writes and validates Terraform files for the design | Vertex AI + local `terraform fmt/validate` |
| Security reviewer | Runs deterministic rules; returns PASS or FIX with findings; exits the loop on PASS | Python rules + Gemini narration |
| FinOps agent | Prices the resources from an assumption table and suggests savings | Python estimator + Gemini |
| Deployer (plan) | Static review, `terraform plan` for the sandbox, deploy guard | Python + local `terraform` |
| Human approval | `scripts.approve`; writes a fingerprinted APPROVAL file | Operator's machine |
| Deployer (apply) | Applies the approved saved plan to the sandbox | Python + local `terraform` |
| Observer | Checks the state, drift and project of every resource; writes the audit row | Python + `terraform` |
| Audit | Append-only JSONL, optionally BigQuery | Local file, BigQuery |
| Web UI | Design-only front end on Cloud Run | Cloud Run (private) |
| Platform Terraform | Service accounts, Artifact Registry, BigQuery audit table, GitHub WIF | Applied by a human |

## Flow
1. Request -> Architect -> Terraform generator -> Security reviewer. On FIX, the findings go back to the generator (max 3 iterations).
2. On PASS: FinOps estimate, then the Deployer plans against the sandbox project and checks the plan against the guard.
3. A human reviews the plan summary and approves with the run id.
4. The Deployer applies exactly the saved plan; the Observer verifies and records the outcome.
5. Teardown is a separate human command.

## Environments and trust boundaries
- **Platform project** `gcp-agentops-platform`: the platform's own resources (runtime identity, registry, audit, CI identity). Agents never deploy here.
- **Sandbox project** `gcp-agentops-sandbox`: the only place generated infrastructure is created. Budget alerts apply.
- **Agents may:** read their inputs, write Terraform into the run directory, plan and apply an approved plan to the sandbox.
- **Agents may not:** approve, destroy, deploy to the platform project, run provisioners or modules, or use resource types off the allowlist.

## Security model
Defense in depth: generator prompt rules, static rules (including no-exec and provider allowlist), plan-level guard (allowlist, create-only,
IAM, cost, project), cryptographic binding of approval to the plan, environment pinning of the Terraform project, and a post-apply project check.

## Operations
- Audit events: planned, approved, applied, observed, destroyed, plus refusals and failures.
- CI: offline tests on every push; keyless GCP auth check by Workload Identity Federation.
- Cost: sandbox deployments should be destroyed the same day; the UI scales to zero.

## Verified status
Verified on real GCP: full VPC lifecycle (plan, approve, apply, observe, destroy) in the sandbox; Cloud SQL fix loop to PASS and a guarded plan (not applied);
platform Terraform applied (20 resources); design-only UI on Cloud Run with the planning refusal. To verify and record: BigQuery audit insert, CI run, WIF check.
