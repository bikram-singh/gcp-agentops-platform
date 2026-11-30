output "runner_service_account" {
  value = google_service_account.runner.email
}

output "ci_service_account" {
  value = google_service_account.ci.email
}

output "wif_provider" {
  description = "Use as workload_identity_provider in google-github-actions/auth"
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "audit_table" {
  description = "Value for AGENTOPS_AUDIT_TABLE"
  value       = "${var.project_id}.${google_bigquery_dataset.agentops.dataset_id}.${google_bigquery_table.audit.table_id}"
}

output "artifact_registry" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}
