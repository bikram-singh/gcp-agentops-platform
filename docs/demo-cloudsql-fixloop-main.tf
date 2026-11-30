resource "google_project_service" "apis" {
  for_each = toset([
    "sqladmin.googleapis.com",
    "servicenetworking.googleapis.com",
    "compute.googleapis.com",
    "cloudkms.googleapis.com"
  ])
  service            = each.value
  disable_on_destroy = false
}

resource "google_compute_network" "vpc_network" {
  name                    = "sql-network"
  auto_create_subnetworks = true
}

resource "google_compute_global_address" "private_ip_address" {
  provider      = google
  name          = "google-managed-services-range"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = 16
  network       = google_compute_network.vpc_network.id
}

resource "google_service_networking_connection" "private_vpc_connection" {
  network                 = google_compute_network.vpc_network.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.private_ip_address.name]
}

resource "google_kms_key_ring" "key_ring" {
  name     = "sql-key-ring"
  location = var.region
}

resource "google_kms_crypto_key" "sql_key" {
  name     = "sql-crypto-key"
  key_ring = google_kms_key_ring.key_ring.id
}

resource "google_sql_database_instance" "postgresql_instance" {
  depends_on          = [google_service_networking_connection.private_vpc_connection]
  name                = "postgresql-instance"
  database_version    = "POSTGRES_15"
  region              = var.region
  deletion_protection = var.deletion_protection

  encryption_key_name = google_kms_crypto_key.sql_key.id

  settings {
    tier = "db-f1-micro"

    ip_configuration {
      ipv4_enabled    = false
      private_network = google_compute_network.vpc_network.id
    }

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
    }

    user_labels = var.labels
  }
}
