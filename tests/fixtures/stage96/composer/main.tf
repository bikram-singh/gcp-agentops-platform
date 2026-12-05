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
resource "google_project_service" "composer" {
  project            = var.project_id
  service            = "composer.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "iam" {
  project            = var.project_id
  service            = "iam.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "storage" {
  project            = var.project_id
  service            = "storage.googleapis.com"
  disable_on_destroy = false
}
resource "google_service_account" "comp" {
  project      = var.project_id
  account_id   = "composer-sa-${random_id.suffix.hex}"
  display_name = "composer-sa"
  depends_on   = [google_project_service.iam]
}
data "google_project" "this" {
  project_id = var.project_id
}
resource "google_project_iam_member" "worker" {
  project = var.project_id
  role    = "roles/composer.worker"
  member  = "serviceAccount:${google_service_account.comp.email}"
}
resource "google_service_account_iam_member" "agent" {
  service_account_id = google_service_account.comp.name
  role               = "roles/composer.ServiceAgentV2Ext"
  member             = "serviceAccount:service-${data.google_project.this.number}@cloudcomposer-accounts.iam.gserviceaccount.com"
  depends_on         = [google_project_service.composer]
}
resource "google_storage_bucket" "dags" {
  project                     = var.project_id
  name                        = "composer-${var.project_id}-${random_id.suffix.hex}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
  labels                      = { app = "agentops" }
  depends_on                  = [google_project_service.storage]
}
resource "google_storage_bucket_iam_member" "dags_admin" {
  bucket = google_storage_bucket.dags.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.comp.email}"
}
resource "google_composer_environment" "main" {
  project = var.project_id
  name    = "composer-${random_id.suffix.hex}"
  region  = var.region
  labels  = { app = "agentops" }
  config {
    software_config {
      image_version = "composer-3-airflow-2.10.5"
    }
    node_config {
      service_account = google_service_account.comp.email
    }
    environment_size = "ENVIRONMENT_SIZE_SMALL"
    storage_config {
      bucket = google_storage_bucket.dags.name
    }
  }
  depends_on = [google_project_service.composer, google_project_iam_member.worker, google_service_account_iam_member.agent,
                google_storage_bucket_iam_member.dags_admin]
}
