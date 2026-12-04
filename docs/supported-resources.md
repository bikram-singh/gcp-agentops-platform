# Supported resources

The pipeline writes and reviews Terraform for any GCP resource, but only the types below can be **deployed** to the sandbox.
Each type has a security rule, a sandbox-destroy rule where needed, and a cost entry.

| Area | Terraform types | Security and sandbox rules |
|---|---|---|
| Networking | VPC, subnets, firewall, router, Cloud NAT, VPC access connector, DNS zone and records, internal addresses | No 0.0.0.0/0 ingress, no external IPs, public DNS zones warn |
| Compute | Compute Engine VM | No external IP, own service account, shielded VM warns, deletion protection off |
| Containers | GKE cluster and node pool, Cloud Run service and job (with invoker permissions), Cloud Scheduler | GKE nodes must be private, Workload Identity, Cloud Run internal ingress, deletion protection off |
| Data | Cloud SQL, Memorystore Redis, Cloud Storage, BigQuery dataset and table, Artifact Registry | SQL private IP only, bucket UBLA and public access prevention, deletion protection off on tables |
| Messaging | Pub/Sub topic and subscription | Roles for service accounts only |
| Orchestration | Workflows, Cloud Tasks queue, Eventarc trigger | Workflows and Eventarc should use their own service account |
| Observability | Logging sink and metric, monitoring alert policy and notification channel | Free or near-free |
| Database and edge | Firestore database, Cloud Armor security policy | Firestore needs `deletion_policy = "DELETE"` |
| Security | Secret Manager, KMS, service accounts, project IAM | No keys, no primitive roles, no allUsers |

Not deployable (written and reviewed, refused at plan time): public load balancers and forwarding rules (a public endpoint and a managed certificate need a real domain), Cloud Functions, Spanner,
Memorystore, Dataflow, Composer and anything else not in the table. To add a type: add it to `ALLOWED_TYPES` in
`agents/deployer/guard.py`, add a price or free entry in `policies/cost_assumptions.yaml`, add a security rule if it can be misused,
and add a test. A test fails if an allowed type has no price entry.

## Read-only lookups and API names
- **Data sources:** only read-only lookups are allowed: `google_storage_project_service_account`, `google_project`,
  `google_client_config`, `google_compute_default_service_account`, `google_iam_policy`. They create nothing and are not counted
  as resources. Any other `data` block is refused.
- **APIs:** `google_project_service` may only enable names on `ALLOWED_APIS` in `agents/deployer/guard.py` (for example Cloud KMS is
  `cloudkms.googleapis.com`). A misspelt name is refused at plan time instead of failing during deploy.
- **KMS key rings** can never be deleted in GCP, so the generator adds a random suffix to every key ring name.

## Cost cap
The default cap is USD 275 a month (`AGENTOPS_MAX_MONTHLY_USD`). GKE Autopilot fits under it. A standard GKE cluster with node
pools can exceed it, and the guard then refuses the plan until you raise the cap.
