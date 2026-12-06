# Moving the platform to a new Google Cloud account

When one free-trial account is used up, the same agent, the same domain and the same repository can run on a new account.
Nothing in the code has to change. Everything account-specific is a setting. This page lists every one of them.

## The values that change

| # | Value | Where it lives | Example |
|---|-------|----------------|---------|
| 1 | Platform project id (UI, Cloud Run, load balancer, audit data) | `platform/terraform.tfvars` `project_id`, GitHub variable `AGENTOPS_PLATFORM_PROJECT` | `gcp-agentops-platform-1` |
| 2 | Sandbox project id (where designs are deployed) | `platform/terraform.tfvars` `sandbox_project_id`, GitHub variable `AGENTOPS_SANDBOX_PROJECT` | `gcp-agentops-sandbox-1` |
| 3 | Container image path | `ui_image` in `platform/variables.tf` (the path contains the platform project id) | `asia-south1-docker.pkg.dev/gcp-agentops-platform-1/agentops/ui:v1` |
| 4 | Workload Identity provider | GitHub variable `WIF_PROVIDER` = Terraform output `wif_provider` | `projects/<new number>/locations/global/...` |
| 5 | CI service account | GitHub variable `CI_SERVICE_ACCOUNT` = Terraform output `ci_service_account` | `...@gcp-agentops-platform-1.iam.gserviceaccount.com` |
| 6 | Load balancer IP | DNS A record for `agentops.gcpcloudhub.in` = Terraform output `ui_lb_ip` | new IP |
| 7 | Billing account | link both new projects to it; optional `billing_account_id` and `budget_alert_email` for the budget alert | |

These do not change: the domain `agentops.gcpcloudhub.in`, the allowed users (`ui_allowed_users`), the repository, the region, the code,
and the project numbers (nothing in the code uses a project number; Terraform reads it itself).

The project number is **not** a setting. It is different in every project and is looked up automatically.

## Steps

1. Create the two projects in the new account (same Workspace organization, so IAP and the allowed users keep working) and link billing.
2. Keep the old Terraform state: rename `platform/terraform.tfstate` and `platform/terraform.tfstate.backup` to `*.old-account`, then `terraform init` again.
3. Edit `platform/terraform.tfvars`: `project_id`, `sandbox_project_id`, `ui_image` (build the first image after the registry exists, see below), and keep `ui_allowed_users`.
4. First apply creates the registry: `terraform apply -target=google_artifact_registry_repository.images`, then build and push the image with the new project in the tag, set `ui_image`, and run the full `terraform apply -parallelism=4`.
5. Copy the outputs `wif_provider` and `ci_service_account` into the GitHub repository variables `WIF_PROVIDER` and `CI_SERVICE_ACCOUNT`.
   Add the variables `AGENTOPS_PLATFORM_PROJECT` and `AGENTOPS_SANDBOX_PROJECT` (Settings, Secrets and variables, Actions, Variables).
   If they are not set the evaluation workflow keeps using the original project names.
6. Point the DNS A record of `agentops.gcpcloudhub.in` at the new `ui_lb_ip`. The Google-managed certificate needs a few minutes to a few hours to become active.
7. Open the UI, run one cheap chip, delete it, then run the leftover check.

## Ship block with a project variable

```powershell
$PLATFORM = "gcp-agentops-platform-1"   # change this one line
gcloud builds submit --tag asia-south1-docker.pkg.dev/$PLATFORM/agentops/ui:v$next --project $PLATFORM .
```

## Where the project ids are read from (code)

- `agents/deployer/tools.py` `platform_project()`: `AGENTOPS_PLATFORM_PROJECT`, else `GOOGLE_CLOUD_PROJECT`. Cloud Run gets it from Terraform (`var.project_id`).
- `agents/deployer/tools.py` `sandbox_project()`: `AGENTOPS_SANDBOX_PROJECT`. Cloud Run gets it from Terraform (`var.sandbox_project_id`).
- The guard refuses to deploy into the platform project, whatever its name is.
- `.github/workflows/evals.yml`: the GitHub variables above.
- `.env.example`: for running locally.
