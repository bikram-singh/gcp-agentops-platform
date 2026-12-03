# GitHub Actions authenticates to GCP with short-lived tokens, no service account keys.
resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
  depends_on                = [google_project_service.apis]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub OIDC"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }
  # Only this repository, only the main branch, can use this provider.
  attribute_condition = "assertion.repository == \"${var.github_repo}\" && assertion.ref == \"refs/heads/main\""

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account" "ci" {
  account_id   = "agentops-ci"
  display_name = "AgentOps CI (GitHub Actions)"
  depends_on   = [google_project_service.apis]
}

resource "google_service_account_iam_member" "ci_wif" {
  service_account_id = google_service_account.ci.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repo}"
}

# Read-only for now; extend deliberately when a workflow needs more.
resource "google_project_iam_member" "ci_viewer" {
  project = var.project_id
  role    = "roles/viewer"
  member  = "serviceAccount:${google_service_account.ci.email}"
}

# The scheduled agent evaluation workflow calls Gemini on Vertex AI.
resource "google_project_iam_member" "ci_vertex" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.ci.email}"
}

# The evaluation workflow leaves a small result file in the UI's bucket (evals/ only, create-only), and the UI shows it.
resource "google_storage_bucket_iam_member" "ci_eval_results" {
  bucket = google_storage_bucket.ui_data.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.ci.email}"

  condition {
    title      = "evals-prefix-only"
    expression = "resource.name.startsWith(\"projects/_/buckets/${google_storage_bucket.ui_data.name}/objects/evals/\")"
  }
}
