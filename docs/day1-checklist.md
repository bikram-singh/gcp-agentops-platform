# Day-1 checklist
- [ ] Create project `gcp-agentops-platform` under your org, link the $300 trial billing account
- [ ] Check trial credit expiry date; plan to finish before it
- [ ] Budget alerts: $50, $100, $200 (Billing > Budgets)
- [ ] Billing export to BigQuery (needed by FinOps agent)
- [ ] Enable APIs: aiplatform, run, cloudbuild, artifactregistry, bigquery, pubsub, firestore, secretmanager, cloudkms, iam, iamcredentials, cloudasset, recommender, logging, monitoring, cloudresourcemanager, serviceusage
- [ ] Check quotas in asia-south1 for Cloud SQL, GKE, Cloud Run
- [ ] Confirm Org Policy/VPC-SC access at org level; skip SCC Premium (paid)
- [ ] Create GCS bucket for Terraform state; sandbox project for Deployer test deploys
- [ ] Create GitHub repo, set up Workload Identity Federation for GitHub Actions
