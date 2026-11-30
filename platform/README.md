# Platform infrastructure (gcp-agentops-platform)

Creates: required APIs, runtime service account, Artifact Registry, BigQuery audit dataset and table,
and Workload Identity Federation for GitHub Actions (this repo, `main` branch only, no keys).

This is applied by a human, directly, because it is the platform itself (the agents deploy only to the sandbox).

```powershell
cd platform
terraform init
terraform plan -out=tfplan
terraform apply tfplan
```
If you already created the dataset/table with `bq mk`, import them first or delete them. Do not do both.

After apply:
- add `AGENTOPS_AUDIT_TABLE=<audit_table output>` to `.env`
- use `wif_provider` and `ci_service_account` in GitHub Actions auth
