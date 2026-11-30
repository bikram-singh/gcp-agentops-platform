# Low-Level Design

## Repository layout
```
agents/common/       config.py (MODEL, OUTPUT_DIR), audit.py (JSONL + optional BigQuery)
agents/architect/    LlmAgent, output_key "design"
agents/terraform_generator/  tools: write_terraform_files, validate_terraform; output_key "terraform_result"
agents/security_reviewer/    rules.py (deterministic), tools.review_terraform (escalates on PASS); output_key "security_review"
agents/finops/       tools.estimate_cost reads policies/cost_assumptions.yaml; output_key "cost_estimate"
agents/deployer/     guard.py, approval.py, tools.py (plan_terraform, apply_plan), agent.py (planner, applier)
agents/observer/     tools.check_deployment, write_audit
agents/orchestrator/ agent.py (plan pipeline), deploy.py (apply + observe)
scripts/             run_local, approve, deploy_local, teardown, probe_models
ui/app.py            FastAPI: GET /, POST /api/run, GET /healthz
platform/            Terraform for the platform project
```

## Orchestration (Google ADK)
`SequentialAgent[architect, LoopAgent(build_and_review, max_iterations=3)[generator, reviewer], finops, deployer_planner]`.
State flows through `output_key`s; the generator reads `{design}` and optional `{security_review?}`/`{terraform_result?}`.
The reviewer sets `tool_context.actions.escalate = True` on PASS to leave the loop.
Deploy pipeline: `SequentialAgent[deployer_applier, observer]`.

## Security reviewer rules
Parsed with python-hcl2. Resource rules: SQL-PRIVATE, SQL-PEERING, OPEN-CIDR, PUBLIC-IAM, PRIMITIVE-ROLE, SA-KEY, BUCKET-UBLA, BUCKET-PAP,
HARDCODED-SECRET, RUN-INGRESS, CMEK (warn), LABELS (warn), HARDCODED-PROJECT, NON-GCP-RESOURCE, NO-EXEC.
Document rules: NO-MODULES, NO-EXEC (provisioners, `data "external"`), PROVIDER-ALLOWLIST. Verdict is FIX if any FAIL, else PASS.

## Deploy guard (`guard.evaluate_plan`)
Input: `terraform show -json` plan. Violations: type not in allowlist; actions other than `["create"]`; resource project different from the sandbox;
project IAM member not a service account or a primitive role; Cloud SQL `deletion_protection` not false; cost above `AGENTOPS_MAX_MONTHLY_USD`.

## Approval and apply
`plan_terraform` writes `plan_summary.json` (with a SHA-256 fingerprint of `tfplan` and all `.tf` files). `scripts.approve` shows the summary, requires the run id typed
by the human, and writes `APPROVAL.json`. `apply_plan` recomputes the fingerprint; any change, a different project, or an already-applied run is refused.
All Terraform subprocesses run with `GOOGLE_PROJECT`, `GOOGLE_CLOUD_PROJECT`, `GCLOUD_PROJECT` and `CLOUDSDK_CORE_PROJECT` forced to the sandbox.
`AGENTOPS_DEPLOY_ENABLED=false` makes plan and apply refuse (used by the UI container).

## Configuration
| Variable | Purpose |
|---|---|
| GOOGLE_GENAI_USE_VERTEXAI, GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION | Vertex AI access |
| AGENTOPS_MODEL | Gemini model name |
| AGENTOPS_OUTPUT_DIR | Run directories and audit file |
| AGENTOPS_SANDBOX_PROJECT | The only deploy target |
| AGENTOPS_MAX_MONTHLY_USD | Cost cap for the guard |
| AGENTOPS_AUDIT_TABLE | Optional BigQuery table `project.dataset.table` |
| AGENTOPS_DEPLOY_ENABLED | `false` disables plan and apply |

## Audit record
`ts, event, run_id, actor, details(JSON string)`; events: planned, approved, applied, observed, destroyed, plan_blocked, apply_refused, apply_failed, destroy_failed.

## Tests
Offline only: rule tests, guard tests, approval tamper test, orchestrator run with a scripted fake model (including the fix loop), UI endpoint tests.
Real Terraform and GCP behavior is verified manually in the sandbox.
