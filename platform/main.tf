locals {
  apis = [
    "aiplatform.googleapis.com",
    "bigquery.googleapis.com",
    "artifactregistry.googleapis.com",
    "run.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "sts.googleapis.com",
    "cloudresourcemanager.googleapis.com",
  ]
}

resource "google_project_service" "apis" {
  for_each           = toset(local.apis)
  project            = var.project_id
  service            = each.key
  disable_on_destroy = false
}

# Identity the agents run as (Cloud Run / Agent Engine later). Least privilege, no keys.
resource "google_service_account" "runner" {
  account_id   = "agentops-runner"
  display_name = "AgentOps runtime"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "runner_vertex" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.runner.email}"
}

resource "google_project_iam_member" "runner_logs" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.runner.email}"
}

resource "google_artifact_registry_repository" "images" {
  repository_id = "agentops"
  location      = var.region
  format        = "DOCKER"
  description   = "Container images for the AgentOps UI and agents"
  labels        = var.labels
  depends_on    = [google_project_service.apis]
}

# Audit trail: scripts/agents write rows here when AGENTOPS_AUDIT_TABLE is set.
resource "google_bigquery_dataset" "agentops" {
  dataset_id                 = "agentops"
  location                   = var.region
  description                = "AgentOps audit trail"
  delete_contents_on_destroy = false
  labels                     = var.labels
  depends_on                 = [google_project_service.apis]
}

resource "google_bigquery_table" "audit" {
  dataset_id          = google_bigquery_dataset.agentops.dataset_id
  table_id            = "audit"
  deletion_protection = true
  labels              = var.labels

  schema = jsonencode([
    { name = "ts", type = "TIMESTAMP", mode = "REQUIRED" },
    { name = "event", type = "STRING", mode = "REQUIRED" },
    { name = "run_id", type = "STRING", mode = "REQUIRED" },
    { name = "actor", type = "STRING", mode = "NULLABLE" },
    { name = "details", type = "STRING", mode = "NULLABLE" },
  ])
}

resource "google_bigquery_dataset_iam_member" "runner_audit_writer" {
  dataset_id = google_bigquery_dataset.agentops.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.runner.email}"
}
