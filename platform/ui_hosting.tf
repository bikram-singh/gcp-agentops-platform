# Hosted UI: Cloud Run (always-on, one instance) behind a global load balancer, signed in with IAP.
# Applied by a human, like the rest of this folder. See docs/hosting.md for the order of steps.

data "google_project" "this" {
  project_id = var.project_id
}

locals {
  ui_service = "agentops-ui"
  ui_audience = "/projects/${data.google_project.this.number}/locations/${var.region}/services/${local.ui_service}"
}

resource "google_project_service" "ui_apis" {
  for_each           = toset(["compute.googleapis.com", "iap.googleapis.com", "storage.googleapis.com", "cloudbilling.googleapis.com", "cloudasset.googleapis.com"])
  project            = var.project_id
  service            = each.key
  disable_on_destroy = false
}

# ---- identity the hosted UI runs as ----
resource "google_service_account" "ui" {
  account_id   = "agentops-ui"
  display_name = "AgentOps hosted UI"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "ui_vertex" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.ui.email}"
}

resource "google_project_iam_member" "ui_logs" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.ui.email}"
}

resource "google_bigquery_dataset_iam_member" "ui_audit_writer" {
  dataset_id = google_bigquery_dataset.agentops.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.ui.email}"
}

# The sandbox project only. Owner is used because the generated stacks also set resource-level IAM
# (bucket, topic, service account bindings), which Editor cannot do. The deploy guard still limits what can be created.
resource "google_project_iam_member" "ui_sandbox_owner" {
  project = var.sandbox_project_id
  role    = "roles/owner"
  member  = "serviceAccount:${google_service_account.ui.email}"
}

# ---- storage for run files (plans, approvals, markers) and Terraform state ----
resource "google_storage_bucket" "ui_data" {
  name                        = "${var.project_id}-agentops-ui-data"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
  labels                      = var.labels

  versioning {
    enabled = true
  }
  depends_on = [google_project_service.ui_apis]
}

resource "google_storage_bucket_iam_member" "ui_data_admin" {
  bucket = google_storage_bucket.ui_data.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.ui.email}"
}

# ---- the service ----
resource "google_cloud_run_v2_service" "ui" {
  provider            = google-beta
  name                = local.ui_service
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL" # IAP is enforced by Cloud Run itself on every path
  iap_enabled         = true
  deletion_protection = false
  labels              = var.labels

  template {
    service_account                  = google_service_account.ui.email
    timeout                          = "3600s"
    max_instance_request_concurrency = 20
    execution_environment            = "EXECUTION_ENVIRONMENT_GEN2"

    # One always-on instance with CPU always allocated: deploys run in the background for minutes.
    scaling {
      min_instance_count = 1
      max_instance_count = 1
    }

    containers {
      image = var.ui_image

      resources {
        limits            = { cpu = var.ui_cpu, memory = var.ui_memory }
        cpu_idle          = false
        startup_cpu_boost = true
      }

      env {
        name  = "AGENTOPS_UI_ACTIONS"
        value = "true"
      }
      env {
        name  = "AGENTOPS_DEPLOY_ENABLED"
        value = "true"
      }
      env {
        name  = "AGENTOPS_ALLOWED_HOSTS"
        value = var.ui_domain
      }
      env {
        name  = "AGENTOPS_IAP_AUDIENCE"
        value = local.ui_audience
      }
      env {
        name  = "AGENTOPS_ALLOWED_USERS"
        value = join(",", var.ui_allowed_users)
      }
      env {
        name  = "AGENTOPS_SANDBOX_PROJECT"
        value = var.sandbox_project_id
      }
      env {
        name  = "AGENTOPS_SERVICE_PROJECT"
        value = var.service_project_id
      }
      env {
        name  = "AGENTOPS_MAX_MONTHLY_USD"
        value = tostring(var.ui_max_monthly_usd)
      }
      env {
        name  = "AGENTOPS_MAX_MONTHLY_INR"
        value = tostring(var.ui_max_monthly_inr)
      }
      env {
        name  = "AGENTOPS_ALLOWED_REGIONS"
        value = var.ui_allowed_regions
      }
      env {
        name  = "AGENTOPS_DAILY_DESIGNS"
        value = tostring(var.ui_daily_designs)
      }
      env {
        name  = "AGENTOPS_OUTPUT_DIR"
        value = "/data/output"
      }
      env {
        name  = "AGENTOPS_STATE_BUCKET"
        value = google_storage_bucket.ui_data.name
      }
      env {
        name  = "AGENTOPS_EVALS_DIR"
        value = "/data/evals"
      }
      env {
        name  = "AGENTOPS_TF_LOCAL_DIR"
        value = "/tmp/tf"
      }
      env {
        name  = "AGENTOPS_AUDIT_TABLE"
        value = "${var.project_id}.${google_bigquery_dataset.agentops.dataset_id}.${google_bigquery_table.audit.table_id}"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }

      volume_mounts {
        name       = "data"
        mount_path = "/data"
      }
    }

    volumes {
      name = "data"
      gcs {
        bucket    = google_storage_bucket.ui_data.name
        read_only = false
      }
    }
  }

  # Cloud Run sets a service-level scaling block itself; ignoring it avoids a false diff on every plan.
  lifecycle {
    ignore_changes = [scaling]
  }

  depends_on = [
    google_project_service.apis,
    google_storage_bucket_iam_member.ui_data_admin,
    google_project_iam_member.ui_vertex,
  ]
}

# IAP calls Cloud Run as its own service agent. Create the agent first (see docs/hosting.md, step 2).
resource "google_cloud_run_v2_service_iam_member" "iap_invoker" {
  project  = google_cloud_run_v2_service.ui.project
  location = google_cloud_run_v2_service.ui.location
  name     = google_cloud_run_v2_service.ui.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-iap.iam.gserviceaccount.com"
}

# Who may sign in. Everyone else is stopped by Google before reaching the app.
resource "google_iap_web_cloud_run_service_iam_member" "users" {
  for_each               = toset(var.ui_allowed_users)
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.ui.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = "user:${each.key}"
}

# ---- public address: global external Application Load Balancer + managed certificate ----
resource "google_compute_global_address" "ui" {
  name       = "agentops-ui-ip"
  depends_on = [google_project_service.ui_apis]
}

resource "google_compute_region_network_endpoint_group" "ui" {
  name                  = "agentops-ui-neg"
  region                = var.region
  network_endpoint_type = "SERVERLESS"

  cloud_run {
    service = google_cloud_run_v2_service.ui.name
  }
}

resource "google_compute_backend_service" "ui" {
  name                  = "agentops-ui-backend"
  protocol              = "HTTPS"
  load_balancing_scheme = "EXTERNAL_MANAGED"

  backend {
    group = google_compute_region_network_endpoint_group.ui.id
  }
}

resource "google_compute_managed_ssl_certificate" "ui" {
  name = "agentops-ui-cert"

  managed {
    domains = [var.ui_domain]
  }
}

resource "google_compute_url_map" "ui" {
  name            = "agentops-ui-urlmap"
  default_service = google_compute_backend_service.ui.id
}

resource "google_compute_target_https_proxy" "ui" {
  name             = "agentops-ui-https-proxy"
  url_map          = google_compute_url_map.ui.id
  ssl_certificates = [google_compute_managed_ssl_certificate.ui.id]
}

resource "google_compute_global_forwarding_rule" "ui_https" {
  name                  = "agentops-ui-https"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  port_range            = "443"
  target                = google_compute_target_https_proxy.ui.id
  ip_address            = google_compute_global_address.ui.id
}

# http:// -> https:// so a typed address without https still works.
resource "google_compute_url_map" "ui_redirect" {
  name = "agentops-ui-redirect"

  default_url_redirect {
    https_redirect         = true
    redirect_response_code = "MOVED_PERMANENTLY_DEFAULT"
    strip_query            = false
  }
}

resource "google_compute_target_http_proxy" "ui_redirect" {
  name    = "agentops-ui-http-proxy"
  url_map = google_compute_url_map.ui_redirect.id
}

resource "google_compute_global_forwarding_rule" "ui_http" {
  name                  = "agentops-ui-http"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  port_range            = "80"
  target                = google_compute_target_http_proxy.ui_redirect.id
  ip_address            = google_compute_global_address.ui.id
}

variable "ui_allowed_regions" {
  description = "Regions a sandbox deploy may use, comma separated. The deploy guard blocks any plan outside them. Empty (the default) means any Google Cloud region; set a list such as asia-south1,asia-south2 to restrict."
  type        = string
  default     = ""
}

variable "ui_daily_designs" {
  description = "Designs one person may start in 24 hours. Each design calls Gemini, so this limits model spend."
  type        = number
  default     = 100
}

variable "ui_max_monthly_inr" {
  description = "Monthly worst-case cost cap for one design, in rupees. Converted to USD with the live rate. 0 means use ui_max_monthly_usd instead."
  type        = number
  default     = 70000
}
