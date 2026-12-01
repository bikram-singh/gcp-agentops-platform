# Hosting the UI at https://agentops.gcpcloudhub.in

The same UI you run locally, on Cloud Run behind a load balancer, with Google sign-in (IAP).
Only the accounts in `ui_allowed_users` (default `admin@gcpcloudhub.in`) can open it. Approve, Deploy and Delete still need the run id typed in.

> The Terraform in `platform/ui_hosting.tf` was syntax-checked but not applied or planned in the authoring environment. Run `terraform plan` and read it before applying.

## Cost (always on)
One Cloud Run instance with CPU always allocated (deploys run in the background) plus a global load balancer forwarding rules. Roughly USD 45-60 per month. Delete the stack when you are not using it (`terraform destroy -target` the `ui_*` resources, or set `min_instance_count = 0`, which makes background deploys unreliable).

## Steps (PowerShell, platform project `gcp-agentops-platform`)

1. Build and push the image
```
gcloud builds submit --project gcp-agentops-platform --tag asia-south1-docker.pkg.dev/gcp-agentops-platform/agentops/ui:v2 .
```
(The `agentops` Artifact Registry repo must exist; use the one the platform already created, or change `ui_image`.)

2. Create the IAP service agent (once)
```
gcloud beta services identity create --service=iap.googleapis.com --project gcp-agentops-platform
```

3. Apply
```
cd platform
terraform init
terraform plan
terraform apply
terraform output ui_lb_ip
```
If the apply fails on the IAP invoker binding, step 2 has not finished; wait a minute and apply again.

4. DNS at Hostinger: add an **A record**, name `agentops`, value = `ui_lb_ip`, TTL 300. Remove any AAAA or old record for the same name.

5. Wait for the certificate (10-60 minutes after DNS resolves)
```
gcloud compute ssl-certificates describe agentops-ui-cert --global --project gcp-agentops-platform --format="value(managed.status)"
```
Wait for `ACTIVE`, then open https://agentops.gcpcloudhub.in and sign in with `admin@gcpcloudhub.in`.

## First sign-in notes
- If Google shows "access denied", the account is not in `ui_allowed_users`, or IAP's OAuth consent screen is unset: configure it once in Console > Google Auth platform (Internal).
- The page header shows the mode banner; actions only work when IAP identity is verified.

## What is different when hosted
- Every action carries a signed IAP identity that the app verifies; audit rows and approvals record the email, not an OS user.
- Run files live in `<project>-agentops-ui-data` (mounted at /data); Terraform state is in the same bucket under `tfstate/<run id>/`. Terraform's working data sits on local disk and is rebuilt automatically after a restart.
- The UI service account has Owner on the **sandbox project only**. The deploy guard still checks every plan (allowlist, cost cap, sandbox project).
- Local mode is unchanged.
