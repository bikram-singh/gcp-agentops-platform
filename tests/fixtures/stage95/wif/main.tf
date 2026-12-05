variable "project_id" { type = string }
variable "region" {
  type    = string
  default = "asia-south1"
}
variable "deletion_protection" {
  type    = bool
  default = false
}
resource "random_id" "suffix" { byte_length = 2 }

resource "google_project_service" "iam" {
  project            = var.project_id
  service            = "iam.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "sts" {
  project            = var.project_id
  service            = "sts.googleapis.com"
  disable_on_destroy = false
}
resource "google_iam_workload_identity_pool" "gh" {
  project                   = var.project_id
  workload_identity_pool_id = "gh-pool-${random_id.suffix.hex}"
  display_name              = "GitHub Actions"
  depends_on                = [google_project_service.iam]
}
resource "google_iam_workload_identity_pool_provider" "gh" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.gh.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub OIDC"
  attribute_mapping = {
    "google.subject"             = "assertion.sub"
    "attribute.repository"       = "assertion.repository"
    "attribute.repository_owner" = "assertion.repository_owner"
  }
  attribute_condition = "assertion.repository == 'bikram-singh/gcp-agentops-platform'"
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}
resource "google_service_account" "ci" {
  project      = var.project_id
  account_id   = "gh-ci-${random_id.suffix.hex}"
  display_name = "GitHub pipeline"
}
resource "google_service_account_iam_member" "wif" {
  service_account_id = google_service_account.ci.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.gh.name}/attribute.repository/bikram-singh/gcp-agentops-platform"
}
