variable "project_id" { type = string }
variable "service_project_id" { type = string }
variable "region" {
  type    = string
  default = "asia-south1"
}
resource "random_id" "suffix" { byte_length = 2 }
resource "google_project_service" "compute_host" {
  project            = var.project_id
  service            = "compute.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "compute_svc" {
  project            = var.service_project_id
  service            = "compute.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "iam_svc" {
  project            = var.service_project_id
  service            = "iam.googleapis.com"
  disable_on_destroy = false
}
resource "google_compute_network" "host" {
  project                 = var.project_id
  name                    = "shared-vpc-${random_id.suffix.hex}"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.compute_host]
}
resource "google_compute_subnetwork" "shared" {
  project                  = var.project_id
  name                     = "shared-sub-${random_id.suffix.hex}"
  region                   = var.region
  network                  = google_compute_network.host.id
  ip_cidr_range            = "10.60.0.0/24"
  private_ip_google_access = true
}
resource "google_compute_firewall" "iap" {
  project       = var.project_id
  name          = "shared-iap-${random_id.suffix.hex}"
  network       = google_compute_network.host.name
  direction     = "INGRESS"
  source_ranges = ["10.60.0.0/24", "35.235.240.0/20"]
  allow {
    protocol = "icmp"
  }
  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
}
resource "google_service_account" "svc_vm" {
  project      = var.service_project_id
  account_id   = "svc-vm-${random_id.suffix.hex}"
  display_name = "service project VM"
  depends_on   = [google_project_service.iam_svc]
}
resource "google_compute_subnetwork_iam_member" "svc_vm" {
  project    = var.project_id
  region     = var.region
  subnetwork = google_compute_subnetwork.shared.name
  role       = "roles/compute.networkUser"
  member     = "serviceAccount:${google_service_account.svc_vm.email}"
}
resource "google_compute_instance" "svc_vm" {
  project      = var.service_project_id
  name         = "svc-vm-${random_id.suffix.hex}"
  zone         = "${var.region}-a"
  machine_type = "e2-micro"
  labels       = { app = "agentops" }
  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
    }
  }
  network_interface {
    subnetwork = google_compute_subnetwork.shared.self_link
  }
  service_account {
    email  = google_service_account.svc_vm.email
    scopes = ["cloud-platform"]
  }
  shielded_instance_config {
    enable_secure_boot = true
  }
  depends_on = [google_compute_subnetwork_iam_member.svc_vm, google_project_service.compute_svc, google_compute_firewall.iap]
}
