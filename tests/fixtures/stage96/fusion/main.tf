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
resource "google_project_service" "datafusion" {
  project            = var.project_id
  service            = "datafusion.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service_identity" "datafusion" {
  provider   = google-beta
  project    = var.project_id
  service    = "datafusion.googleapis.com"
  depends_on = [google_project_service.datafusion]
}
resource "google_data_fusion_instance" "main" {
  project                       = var.project_id
  name                          = "fusion-${random_id.suffix.hex}"
  region                        = var.region
  type                          = "DEVELOPER"
  enable_stackdriver_logging    = false
  enable_stackdriver_monitoring = false
  private_instance              = false
  labels                        = { app = "agentops" }
  depends_on                    = [google_project_service_identity.datafusion]
}
