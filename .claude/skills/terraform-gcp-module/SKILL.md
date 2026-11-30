---
name: terraform-gcp-module
description: Scaffold or modify a Terraform module for a GCP service following this repo's standards. Use when creating infra/modules/* or editing Terraform.
---
1. Create `infra/modules/<service>/{main,variables,outputs,versions}.tf`.
2. Required variables: `project_id`, `region` (default asia-south1), `labels`.
3. Apply labels `app=agentops`, `env`, `owner`. Private IPs, CMEK optional var, least-privilege SA.
4. No secrets inline; reference Secret Manager.
5. Run `terraform fmt` and `terraform validate`; add an example under `examples/`.
