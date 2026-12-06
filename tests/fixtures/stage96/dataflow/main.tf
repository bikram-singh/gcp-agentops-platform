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
resource "google_project_service" "dataflow" {
  project            = var.project_id
  service            = "dataflow.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service_identity" "dataflow" {
  provider   = google-beta
  project    = var.project_id
  service    = "dataflow.googleapis.com"
  depends_on = [google_project_service.dataflow]
}
resource "google_project_service" "compute" {
  project            = var.project_id
  service            = "compute.googleapis.com"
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
resource "google_compute_network" "vpc" {
  project                 = var.project_id
  name                    = "de-vpc-${random_id.suffix.hex}"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.compute]
}
resource "google_compute_subnetwork" "sub" {
  project                  = var.project_id
  name                     = "de-sub-${random_id.suffix.hex}"
  region                   = var.region
  network                  = google_compute_network.vpc.id
  ip_cidr_range            = "10.30.0.0/24"
  private_ip_google_access = true
}
resource "google_compute_firewall" "internal" {
  project   = var.project_id
  name      = "de-internal-${random_id.suffix.hex}"
  network   = google_compute_network.vpc.name
  direction = "INGRESS"
  source_ranges = ["10.30.0.0/24"]
  allow {
    protocol = "tcp"
  }
  allow {
    protocol = "udp"
  }
  allow {
    protocol = "icmp"
  }
}
resource "google_service_account" "df" {
  project      = var.project_id
  account_id   = "dataflow-sa-${random_id.suffix.hex}"
  display_name = "dataflow-sa"
  depends_on   = [google_project_service.iam]
}
resource "google_project_iam_member" "worker" {
  project = var.project_id
  role    = "roles/dataflow.worker"
  member  = "serviceAccount:${google_service_account.df.email}"
}
resource "google_storage_bucket" "work" {
  project                     = var.project_id
  name                        = "df-${var.project_id}-${random_id.suffix.hex}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
  labels                      = { app = "agentops" }
  depends_on                  = [google_project_service.storage]
}
resource "google_storage_bucket_iam_member" "work_admin" {
  bucket = google_storage_bucket.work.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.df.email}"
}
resource "google_dataflow_job" "wordcount" {
  project               = var.project_id
  name                  = "wordcount-${random_id.suffix.hex}"
  region                = var.region
  template_gcs_path     = "gs://dataflow-templates/latest/Word_Count"
  temp_gcs_location     = "gs://${google_storage_bucket.work.name}/tmp"
  service_account_email = google_service_account.df.email
  subnetwork            = google_compute_subnetwork.sub.self_link
  ip_configuration      = "WORKER_IP_PRIVATE"
  machine_type          = "e2-standard-2"
  max_workers           = 2
  on_delete             = "cancel"
  labels                = { app = "agentops" }
  parameters = {
    inputFile = "gs://dataflow-samples/shakespeare/kinglear.txt"
    output    = "gs://${google_storage_bucket.work.name}/out/counts"
  }
  depends_on = [google_project_service_identity.dataflow, google_project_iam_member.worker, google_storage_bucket_iam_member.work_admin, google_compute_firewall.internal]
}
