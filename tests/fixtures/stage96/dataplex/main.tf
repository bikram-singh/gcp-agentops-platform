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
resource "google_project_service" "dataplex" {
  project            = var.project_id
  service            = "dataplex.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "storage" {
  project            = var.project_id
  service            = "storage.googleapis.com"
  disable_on_destroy = false
}
resource "google_storage_bucket" "lake_data" {
  project                     = var.project_id
  name                        = "lake-${var.project_id}-${random_id.suffix.hex}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
  labels                      = { app = "agentops" }
  depends_on                  = [google_project_service.storage]
}
resource "google_dataplex_lake" "main" {
  project    = var.project_id
  name       = "lake-${random_id.suffix.hex}"
  location   = var.region
  labels     = { app = "agentops" }
  depends_on = [google_project_service.dataplex]
}
resource "google_dataplex_zone" "raw" {
  project  = var.project_id
  name     = "raw-${random_id.suffix.hex}"
  location = var.region
  lake     = google_dataplex_lake.main.name
  type     = "RAW"
  labels   = { app = "agentops" }
  discovery_spec {
    enabled = false
  }
  resource_spec {
    location_type = "SINGLE_REGION"
  }
}
resource "google_dataplex_asset" "files" {
  project       = var.project_id
  name          = "files-${random_id.suffix.hex}"
  location      = var.region
  lake          = google_dataplex_lake.main.name
  dataplex_zone = google_dataplex_zone.raw.name
  labels        = { app = "agentops" }
  discovery_spec {
    enabled = false
  }
  resource_spec {
    name = "projects/${var.project_id}/buckets/${google_storage_bucket.lake_data.name}"
    type = "STORAGE_BUCKET"
  }
  depends_on = [google_storage_bucket.lake_data]
}
