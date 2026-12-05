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
resource "google_project_service" "dns" {
  project            = var.project_id
  service            = "dns.googleapis.com"
  disable_on_destroy = false
}
resource "google_compute_network" "hub" {
  project                 = var.project_id
  name                    = "vpc-hub-${random_id.suffix.hex}"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.compute]
}
resource "google_compute_network" "spoke" {
  project                 = var.project_id
  name                    = "vpc-spoke-${random_id.suffix.hex}"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.compute]
}
resource "google_compute_subnetwork" "hub" {
  project       = var.project_id
  name          = "sb-hub-${random_id.suffix.hex}"
  region        = var.region
  network       = google_compute_network.hub.id
  ip_cidr_range = "10.10.0.0/24"
}
resource "google_compute_subnetwork" "spoke" {
  project       = var.project_id
  name          = "sb-spoke-${random_id.suffix.hex}"
  region        = var.region
  network       = google_compute_network.spoke.id
  ip_cidr_range = "10.20.0.0/24"
}
resource "google_dns_managed_zone" "hub" {
  project       = var.project_id
  name          = "hub-zone-${random_id.suffix.hex}"
  dns_name      = "corp.example.com."
  visibility    = "private"
  force_destroy = true
  labels        = { app = "agentops" }
  private_visibility_config {
    networks {
      network_url = google_compute_network.hub.id
    }
  }
  depends_on = [google_project_service.dns]
}
resource "google_dns_record_set" "app" {
  project      = var.project_id
  managed_zone = google_dns_managed_zone.hub.name
  name         = "app.corp.example.com."
  type         = "A"
  ttl          = 300
  rrdatas      = ["10.10.0.10"]
}
resource "google_dns_managed_zone" "spoke_peer" {
  project    = var.project_id
  name       = "spoke-peer-${random_id.suffix.hex}"
  dns_name   = "corp.example.com."
  visibility = "private"
  labels     = { app = "agentops" }
  private_visibility_config {
    networks {
      network_url = google_compute_network.spoke.id
    }
  }
  peering_config {
    target_network {
      network_url = google_compute_network.hub.id
    }
  }
  depends_on = [google_dns_managed_zone.hub]
}
