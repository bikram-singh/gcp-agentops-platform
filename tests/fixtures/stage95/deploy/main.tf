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

resource "google_project_service" "clouddeploy" {
  project            = var.project_id
  service            = "clouddeploy.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "run" {
  project            = var.project_id
  service            = "run.googleapis.com"
  disable_on_destroy = false
}
resource "google_service_account" "deployer" {
  project      = var.project_id
  account_id   = "deploy-sa-${random_id.suffix.hex}"
  display_name = "Cloud Deploy runner"
}
resource "google_project_iam_member" "job_runner" {
  project = var.project_id
  role    = "roles/clouddeploy.jobRunner"
  member  = "serviceAccount:${google_service_account.deployer.email}"
}
resource "google_project_iam_member" "run_developer" {
  project = var.project_id
  role    = "roles/run.developer"
  member  = "serviceAccount:${google_service_account.deployer.email}"
}
resource "google_clouddeploy_target" "dev" {
  project  = var.project_id
  location = var.region
  name     = "dev-${random_id.suffix.hex}"
  run {
    location = "projects/${var.project_id}/locations/${var.region}"
  }
  execution_configs {
    usages          = ["RENDER", "DEPLOY"]
    service_account = google_service_account.deployer.email
  }
  depends_on = [google_project_service.clouddeploy, google_project_service.run]
}
resource "google_clouddeploy_target" "prod" {
  project          = var.project_id
  location         = var.region
  name             = "prod-${random_id.suffix.hex}"
  require_approval = true
  run {
    location = "projects/${var.project_id}/locations/${var.region}"
  }
  execution_configs {
    usages          = ["RENDER", "DEPLOY"]
    service_account = google_service_account.deployer.email
  }
  depends_on = [google_project_service.clouddeploy, google_project_service.run]
}
resource "google_clouddeploy_delivery_pipeline" "pipe" {
  project  = var.project_id
  location = var.region
  name     = "pipeline-${random_id.suffix.hex}"
  serial_pipeline {
    stages {
      target_id = google_clouddeploy_target.dev.name
    }
    stages {
      target_id = google_clouddeploy_target.prod.name
    }
  }
  depends_on = [google_project_service.clouddeploy]
}
