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

terraform {
  required_providers {
    google-beta = {
      source  = "hashicorp/google-beta"
      version = "~> 6.0"
    }
  }
}
provider "google-beta" {
  project = var.project_id
  region  = var.region
}
resource "google_project_service" "pubsub" {
  project            = var.project_id
  service            = "pubsub.googleapis.com"
  disable_on_destroy = false
}
resource "google_pubsub_schema" "orders" {
  project    = var.project_id
  name       = "orders-schema-${random_id.suffix.hex}"
  type       = "AVRO"
  definition = jsonencode({
    type = "record"
    name = "Order"
    fields = [
      { name = "order_id", type = "string" },
      { name = "amount", type = "double" }
    ]
  })
  depends_on = [google_project_service.pubsub]
}
resource "google_pubsub_topic" "orders" {
  project = var.project_id
  name    = "orders-${random_id.suffix.hex}"
  labels  = { app = "agentops" }
  schema_settings {
    schema   = google_pubsub_schema.orders.id
    encoding = "JSON"
  }
}
resource "google_pubsub_topic" "dead_letter" {
  project = var.project_id
  name    = "orders-dlq-${random_id.suffix.hex}"
  labels  = { app = "agentops" }
  depends_on = [google_project_service.pubsub]
}
resource "google_pubsub_subscription" "orders" {
  project                    = var.project_id
  name                       = "orders-sub-${random_id.suffix.hex}"
  topic                      = google_pubsub_topic.orders.id
  ack_deadline_seconds       = 20
  labels                     = { app = "agentops" }
  message_retention_duration = "86400s"
  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "300s"
  }
  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.dead_letter.id
    max_delivery_attempts = 5
  }
}
resource "google_pubsub_subscription" "dead_letter_pull" {
  project = var.project_id
  name    = "orders-dlq-sub-${random_id.suffix.hex}"
  topic   = google_pubsub_topic.dead_letter.id
  labels  = { app = "agentops" }
}
resource "google_project_service_identity" "pubsub" {
  provider   = google-beta
  project    = var.project_id
  service    = "pubsub.googleapis.com"
  depends_on = [google_project_service.pubsub]
}
resource "google_pubsub_topic_iam_member" "dlq_publisher" {
  topic  = google_pubsub_topic.dead_letter.name
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:${google_project_service_identity.pubsub.email}"
}
resource "google_pubsub_subscription_iam_member" "orders_subscriber" {
  subscription = google_pubsub_subscription.orders.name
  role         = "roles/pubsub.subscriber"
  member       = "serviceAccount:${google_project_service_identity.pubsub.email}"
}
