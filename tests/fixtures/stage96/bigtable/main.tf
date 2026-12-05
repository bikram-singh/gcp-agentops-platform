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
resource "google_project_service" "bigtableadmin" {
  project            = var.project_id
  service            = "bigtableadmin.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "bigtable" {
  project            = var.project_id
  service            = "bigtable.googleapis.com"
  disable_on_destroy = false
}
resource "google_bigtable_instance" "main" {
  project             = var.project_id
  name                = "bt-${random_id.suffix.hex}"
  deletion_protection = var.deletion_protection
  labels              = { app = "agentops" }
  cluster {
    cluster_id   = "bt-${random_id.suffix.hex}-c1"
    zone         = "${var.region}-b"
    num_nodes    = 1
    storage_type = "SSD"
  }
  depends_on = [google_project_service.bigtableadmin, google_project_service.bigtable]
}
resource "google_bigtable_table" "events" {
  project       = var.project_id
  name          = "events"
  instance_name = google_bigtable_instance.main.name
  column_family {
    family = "cf1"
  }
}
