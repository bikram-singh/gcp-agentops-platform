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
resource "google_compute_network" "vpc" {
  project                 = var.project_id
  name                    = "vpc-fw-${random_id.suffix.hex}"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.compute]
}
resource "google_compute_subnetwork" "subnet" {
  project       = var.project_id
  name          = "sb-fw-${random_id.suffix.hex}"
  region        = var.region
  network       = google_compute_network.vpc.id
  ip_cidr_range = "10.10.0.0/24"
}
resource "google_compute_network_firewall_policy" "pol" {
  project     = var.project_id
  name        = "fwpol-${random_id.suffix.hex}"
  description = "SSH from IAP and ICMP inside the subnet"
  depends_on  = [google_project_service.compute]
}
resource "google_compute_network_firewall_policy_rule" "iap_ssh" {
  project         = var.project_id
  firewall_policy = google_compute_network_firewall_policy.pol.name
  priority        = 1000
  direction       = "INGRESS"
  action          = "allow"
  enable_logging  = true
  match {
    src_ip_ranges = ["35.235.240.0/20"]
    layer4_configs {
      ip_protocol = "tcp"
      ports       = ["22"]
    }
  }
}
resource "google_compute_network_firewall_policy_rule" "icmp" {
  project         = var.project_id
  firewall_policy = google_compute_network_firewall_policy.pol.name
  priority        = 1100
  direction       = "INGRESS"
  action          = "allow"
  enable_logging  = true
  match {
    src_ip_ranges = [google_compute_subnetwork.subnet.ip_cidr_range]
    layer4_configs {
      ip_protocol = "icmp"
    }
  }
  depends_on = [google_compute_network_firewall_policy_rule.iap_ssh]
}
resource "google_compute_network_firewall_policy_association" "assoc" {
  project           = var.project_id
  name              = "assoc-${random_id.suffix.hex}"
  attachment_target = google_compute_network.vpc.id
  firewall_policy   = google_compute_network_firewall_policy.pol.name
  depends_on        = [google_compute_network_firewall_policy_rule.icmp]
}
