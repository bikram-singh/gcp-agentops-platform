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
resource "google_project_service" "pubsub" {
  project            = var.project_id
  service            = "pubsub.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "storage" {
  project            = var.project_id
  service            = "storage.googleapis.com"
  disable_on_destroy = false
}
terraform {
  required_providers {
    google-beta = {
      source  = "hashicorp/google-beta"
      version = "~> 6.0"
    }
  }
}
provider "google-beta" {
  project = var.project_id
  region  = var.region
}
resource "google_storage_bucket" "landing" {
  project                     = var.project_id
  name                        = "events-${var.project_id}-${random_id.suffix.hex}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
  labels                      = { app = "agentops" }
  depends_on                  = [google_project_service.storage]
}
resource "google_pubsub_topic" "events" {
  project    = var.project_id
  name       = "events-${random_id.suffix.hex}"
  labels     = { app = "agentops" }
  depends_on = [google_project_service.pubsub]
}
resource "google_project_service_identity" "pubsub" {
  provider   = google-beta
  project    = var.project_id
  service    = "pubsub.googleapis.com"
  depends_on = [google_project_service.pubsub]
}
resource "google_storage_bucket_iam_member" "creator" {
  bucket = google_storage_bucket.landing.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_project_service_identity.pubsub.email}"
}
resource "google_storage_bucket_iam_member" "reader" {
  bucket = google_storage_bucket.landing.name
  role   = "roles/storage.legacyBucketReader"
  member = "serviceAccount:${google_project_service_identity.pubsub.email}"
}
resource "google_pubsub_subscription" "to_gcs" {
  project = var.project_id
  name    = "events-to-gcs-${random_id.suffix.hex}"
  topic   = google_pubsub_topic.events.id
  labels  = { app = "agentops" }
  cloud_storage_config {
    bucket          = google_storage_bucket.landing.name
    filename_prefix = "events/"
    max_duration    = "60s"
    text_config {}
  }
  depends_on = [google_storage_bucket_iam_member.creator, google_storage_bucket_iam_member.reader]
}
