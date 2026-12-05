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
resource "google_compute_network" "vpc" {
  project                 = var.project_id
  name                    = "vpc-psc-${random_id.suffix.hex}"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.compute]
}
resource "google_compute_subnetwork" "subnet" {
  project                  = var.project_id
  name                     = "sb-psc-${random_id.suffix.hex}"
  region                   = var.region
  network                  = google_compute_network.vpc.id
  ip_cidr_range            = "10.10.0.0/24"
  private_ip_google_access = true
}
resource "google_compute_global_address" "psc" {
  project      = var.project_id
  name         = "psc-ip-${random_id.suffix.hex}"
  address_type = "INTERNAL"
  purpose      = "PRIVATE_SERVICE_CONNECT"
  network      = google_compute_network.vpc.id
  address      = "10.255.255.254"
}
resource "google_compute_global_forwarding_rule" "psc" {
  project               = var.project_id
  name                  = "psc${random_id.suffix.hex}"
  target                = "all-apis"
  network               = google_compute_network.vpc.id
  ip_address            = google_compute_global_address.psc.id
  load_balancing_scheme = ""
}
resource "google_dns_managed_zone" "googleapis" {
  project    = var.project_id
  name       = "googleapis-${random_id.suffix.hex}"
  dns_name   = "googleapis.com."
  visibility = "private"
  labels     = { app = "agentops" }
  private_visibility_config {
    networks {
      network_url = google_compute_network.vpc.id
    }
  }
  depends_on = [google_project_service.dns]
}
resource "google_dns_record_set" "a" {
  project      = var.project_id
  managed_zone = google_dns_managed_zone.googleapis.name
  name         = "googleapis.com."
  type         = "A"
  ttl          = 300
  rrdatas      = [google_compute_global_address.psc.address]
}
resource "google_dns_record_set" "cname" {
  project      = var.project_id
  managed_zone = google_dns_managed_zone.googleapis.name
  name         = "*.googleapis.com."
  type         = "CNAME"
  ttl          = 300
  rrdatas      = ["googleapis.com."]
}
