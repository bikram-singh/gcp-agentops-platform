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
data "google_project" "this" {
  project_id = var.project_id
}
resource "google_compute_network" "vpc" {
  project                 = var.project_id
  name                    = "vpc-spot-${random_id.suffix.hex}"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.compute]
}
resource "google_compute_subnetwork" "subnet" {
  project                  = var.project_id
  name                     = "sb-spot-${random_id.suffix.hex}"
  region                   = var.region
  network                  = google_compute_network.vpc.id
  ip_cidr_range            = "10.10.0.0/24"
  private_ip_google_access = true
}
resource "google_service_account" "vm" {
  project      = var.project_id
  account_id   = "spot-vm-${random_id.suffix.hex}"
  display_name = "Spot VM"
}
resource "google_compute_resource_policy" "schedule" {
  project = var.project_id
  name    = "vm-schedule-${random_id.suffix.hex}"
  region  = var.region
  instance_schedule_policy {
    vm_start_schedule {
      schedule = "0 8 * * *"
    }
    vm_stop_schedule {
      schedule = "0 20 * * *"
    }
    time_zone = "Asia/Kolkata"
  }
}
resource "google_project_iam_member" "compute_agent" {
  project = var.project_id
  role    = "roles/compute.instanceAdmin.v1"
  member  = "serviceAccount:service-${data.google_project.this.number}@compute-system.iam.gserviceaccount.com"
}
resource "google_compute_instance" "vm" {
  project             = var.project_id
  name                = "spot-vm-${random_id.suffix.hex}"
  machine_type        = "e2-medium"
  zone                = "${var.region}-a"
  deletion_protection = var.deletion_protection
  labels              = { app = "agentops" }
  resource_policies   = [google_compute_resource_policy.schedule.self_link]
  scheduling {
    provisioning_model          = "SPOT"
    preemptible                 = true
    automatic_restart           = false
    instance_termination_action = "STOP"
  }
  boot_disk {
    initialize_params {
      image = "projects/debian-cloud/global/images/family/debian-12"
      size  = 10
      type  = "pd-standard"
    }
  }
  network_interface {
    subnetwork = google_compute_subnetwork.subnet.id
  }
  service_account {
    email  = google_service_account.vm.email
    scopes = ["cloud-platform"]
  }
  shielded_instance_config {
    enable_secure_boot = true
  }
  depends_on = [google_project_iam_member.compute_agent]
}
