variable "project_id" { type = string }
variable "region" {
  type    = string
  default = "asia-south1"
}
resource "random_id" "suffix" { byte_length = 2 }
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
resource "google_compute_network" "host" {
  project                 = var.project_id
  name                    = "host-vpc-${random_id.suffix.hex}"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.compute]
}
resource "google_compute_subnetwork" "team_a" {
  project                  = var.project_id
  name                     = "team-a-sub-${random_id.suffix.hex}"
  region                   = var.region
  network                  = google_compute_network.host.id
  ip_cidr_range            = "10.40.0.0/24"
  private_ip_google_access = true
}
resource "google_compute_subnetwork" "team_b" {
  project                  = var.project_id
  name                     = "team-b-sub-${random_id.suffix.hex}"
  region                   = var.region
  network                  = google_compute_network.host.id
  ip_cidr_range            = "10.50.0.0/24"
  private_ip_google_access = true
}
resource "google_service_account" "team_a" {
  project      = var.project_id
  account_id   = "team-a-${random_id.suffix.hex}"
  display_name = "team-a"
  depends_on   = [google_project_service.iam]
}
resource "google_service_account" "team_b" {
  project      = var.project_id
  account_id   = "team-b-${random_id.suffix.hex}"
  display_name = "team-b"
  depends_on   = [google_project_service.iam]
}
resource "google_compute_subnetwork_iam_member" "team_a" {
  project    = var.project_id
  region     = var.region
  subnetwork = google_compute_subnetwork.team_a.name
  role       = "roles/compute.networkUser"
  member     = "serviceAccount:${google_service_account.team_a.email}"
}
resource "google_compute_subnetwork_iam_member" "team_b" {
  project    = var.project_id
  region     = var.region
  subnetwork = google_compute_subnetwork.team_b.name
  role       = "roles/compute.networkUser"
  member     = "serviceAccount:${google_service_account.team_b.email}"
}
resource "google_compute_firewall" "internal" {
  project       = var.project_id
  name          = "host-internal-${random_id.suffix.hex}"
  network       = google_compute_network.host.name
  direction     = "INGRESS"
  source_ranges = ["10.40.0.0/24", "10.50.0.0/24"]
  allow {
    protocol = "icmp"
  }
}
