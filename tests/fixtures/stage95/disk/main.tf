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

resource "google_project_service" "compute" {
  project            = var.project_id
  service            = "compute.googleapis.com"
  disable_on_destroy = false
}
resource "google_compute_resource_policy" "daily" {
  project = var.project_id
  name    = "daily-snap-${random_id.suffix.hex}"
  region  = var.region
  snapshot_schedule_policy {
    schedule {
      daily_schedule {
        days_in_cycle = 1
        start_time    = "20:00"
      }
    }
    retention_policy {
      max_retention_days    = 7
      on_source_disk_delete = "APPLY_RETENTION_POLICY"
    }
    snapshot_properties {
      storage_locations = [var.region]
      guest_flush       = false
      labels            = { app = "agentops" }
    }
  }
  depends_on = [google_project_service.compute]
}
resource "google_compute_disk" "data" {
  project    = var.project_id
  name       = "data-disk-${random_id.suffix.hex}"
  zone       = "${var.region}-a"
  type       = "pd-standard"
  size       = 10
  labels     = { app = "agentops" }
  depends_on = [google_project_service.compute]
}
resource "google_compute_disk_resource_policy_attachment" "attach" {
  project = var.project_id
  name    = google_compute_resource_policy.daily.name
  disk    = google_compute_disk.data.name
  zone    = google_compute_disk.data.zone
}
