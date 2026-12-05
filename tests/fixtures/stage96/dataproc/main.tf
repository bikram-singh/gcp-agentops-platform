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
resource "google_project_service" "dataproc" {
  project            = var.project_id
  service            = "dataproc.googleapis.com"
  disable_on_destroy = false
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
resource "google_service_account" "dp" {
  project      = var.project_id
  account_id   = "dataproc-sa-${random_id.suffix.hex}"
  display_name = "dataproc-sa"
  depends_on   = [google_project_service.iam]
}
resource "google_project_iam_member" "worker" {
  project = var.project_id
  role    = "roles/dataproc.worker"
  member  = "serviceAccount:${google_service_account.dp.email}"
}
resource "google_storage_bucket" "staging" {
  project                     = var.project_id
  name                        = "dp-stage-${var.project_id}-${random_id.suffix.hex}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
  labels                      = { app = "agentops" }
  depends_on                  = [google_project_service.storage]
}
resource "google_storage_bucket" "temp" {
  project                     = var.project_id
  name                        = "dp-temp-${var.project_id}-${random_id.suffix.hex}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
  labels                      = { app = "agentops" }
  depends_on                  = [google_project_service.storage]
}
resource "google_storage_bucket_iam_member" "stage_admin" {
  bucket = google_storage_bucket.staging.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.dp.email}"
}
resource "google_storage_bucket_iam_member" "temp_admin" {
  bucket = google_storage_bucket.temp.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.dp.email}"
}
resource "google_dataproc_cluster" "main" {
  project = var.project_id
  name    = "dp-${random_id.suffix.hex}"
  region  = var.region
  labels  = { app = "agentops" }
  cluster_config {
    staging_bucket = google_storage_bucket.staging.name
    temp_bucket    = google_storage_bucket.temp.name
    gce_cluster_config {
      zone                   = "${var.region}-a"
      subnetwork             = google_compute_subnetwork.sub.id
      internal_ip_only       = true
      service_account        = google_service_account.dp.email
      service_account_scopes = ["cloud-platform"]
    }
    master_config {
      num_instances = 1
      machine_type  = "e2-standard-2"
      disk_config {
        boot_disk_size_gb = 50
      }
    }
    software_config {
      image_version = "2.2-debian12"
      override_properties = {
        "dataproc:dataproc.allow.zero.workers" = "true"
      }
    }
  }
  depends_on = [google_project_service.dataproc, google_project_iam_member.worker, google_compute_firewall.internal,
                google_storage_bucket_iam_member.stage_admin, google_storage_bucket_iam_member.temp_admin]
}
