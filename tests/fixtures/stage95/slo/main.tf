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

resource "google_project_service" "monitoring" {
  project            = var.project_id
  service            = "monitoring.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "run" {
  project            = var.project_id
  service            = "run.googleapis.com"
  disable_on_destroy = false
}
resource "google_service_account" "app" {
  project      = var.project_id
  account_id   = "app-sa-${random_id.suffix.hex}"
  display_name = "App"
}
resource "google_cloud_run_v2_service" "app" {
  project             = var.project_id
  name                = "app-${random_id.suffix.hex}"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  deletion_protection = var.deletion_protection
  labels              = { app = "agentops" }
  template {
    service_account = google_service_account.app.email
    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"
    }
  }
  lifecycle {
    ignore_changes = [scaling]
  }
  depends_on = [google_project_service.run]
}
resource "google_monitoring_notification_channel" "email" {
  project      = var.project_id
  display_name = "SLO email"
  type         = "email"
  labels       = { email_address = "alerts@example.com" }
  depends_on   = [google_project_service.monitoring]
}
resource "google_monitoring_custom_service" "app" {
  project      = var.project_id
  service_id   = "app-${random_id.suffix.hex}"
  display_name = "App service"
  depends_on   = [google_project_service.monitoring]
}
resource "google_monitoring_slo" "availability" {
  project             = var.project_id
  service             = google_monitoring_custom_service.app.service_id
  slo_id              = "availability"
  display_name        = "99% availability"
  goal                = 0.99
  rolling_period_days = 7
  request_based_sli {
    good_total_ratio {
      bad_service_filter   = "metric.type=\"run.googleapis.com/request_count\" resource.type=\"cloud_run_revision\" resource.label.service_name=\"${google_cloud_run_v2_service.app.name}\" metric.label.response_code_class=\"5xx\""
      total_service_filter = "metric.type=\"run.googleapis.com/request_count\" resource.type=\"cloud_run_revision\" resource.label.service_name=\"${google_cloud_run_v2_service.app.name}\""
    }
  }
}
resource "google_monitoring_alert_policy" "burn" {
  project      = var.project_id
  display_name = "SLO fast burn"
  combiner     = "OR"
  conditions {
    display_name = "Burn rate above 10"
    condition_threshold {
      filter          = "select_slo_burn_rate(\"${google_monitoring_slo.availability.name}\", \"3600s\")"
      comparison      = "COMPARISON_GT"
      threshold_value = 10
      duration        = "0s"
    }
  }
  notification_channels = [google_monitoring_notification_channel.email.id]
}
