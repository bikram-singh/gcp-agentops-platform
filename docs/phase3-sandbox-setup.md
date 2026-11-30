# Phase 3: sandbox setup and deploy flow (PowerShell)

## One-time: create the sandbox project (under your organization, same billing account)
```powershell
gcloud projects create gcp-agentops-sandbox --organization=784883289829
gcloud billing projects link gcp-agentops-sandbox --billing-account=0163A1-90C0A5-F9C62E
gcloud services enable cloudresourcemanager.googleapis.com serviceusage.googleapis.com iam.googleapis.com compute.googleapis.com --project=gcp-agentops-sandbox
```
Add budget alerts for the sandbox in the console, and put `AGENTOPS_SANDBOX_PROJECT=gcp-agentops-sandbox` in `.env`.
If the ID is taken, choose another and use it everywhere.

## Every deployment
1. Plan (nothing is created):  `python -m scripts.run_local "<request>"`  (ends with the Deployer's plan report)
2. Approve (human only):       `python -m scripts.approve <run_id>`
3. Deploy + verify:            `python -m scripts.deploy_local <run_id>`
4. Destroy when finished:      `python -m scripts.teardown <run_id>`

Audit trail: `output/audit.jsonl` (and BigQuery if AGENTOPS_AUDIT_TABLE is set).
Guards: sandbox only; static security review first; resource allowlist; create-only; cost cap;
approval fingerprint (changing the plan or files after approval blocks apply).
