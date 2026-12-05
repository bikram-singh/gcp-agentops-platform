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
resource "google_project_service" "analyticshub" {
  project            = var.project_id
  service            = "analyticshub.googleapis.com"
  disable_on_destroy = false
}
resource "google_project_service" "bigquery" {
  project            = var.project_id
  service            = "bigquery.googleapis.com"
  disable_on_destroy = false
}
resource "google_bigquery_dataset" "sales" {
  project                    = var.project_id
  dataset_id                 = "sales_${random_id.suffix.hex}"
  location                   = var.region
  delete_contents_on_destroy = true
  labels                     = { app = "agentops" }
  depends_on                 = [google_project_service.bigquery]
}
resource "google_bigquery_table" "orders" {
  project             = var.project_id
  dataset_id          = google_bigquery_dataset.sales.dataset_id
  table_id            = "orders"
  deletion_protection = false
  labels              = { app = "agentops" }
  schema = jsonencode([
    { name = "order_id", type = "STRING", mode = "REQUIRED" },
    { name = "amount", type = "FLOAT", mode = "NULLABLE" }
  ])
}
resource "google_bigquery_analytics_hub_data_exchange" "main" {
  project          = var.project_id
  location         = var.region
  data_exchange_id = "sales_exchange_${random_id.suffix.hex}"
  display_name     = "Sales exchange"
  description      = "Private exchange for the sales dataset"
  depends_on       = [google_project_service.analyticshub]
}
resource "google_bigquery_analytics_hub_listing" "sales" {
  project          = var.project_id
  location         = var.region
  data_exchange_id = google_bigquery_analytics_hub_data_exchange.main.data_exchange_id
  listing_id       = "sales_listing_${random_id.suffix.hex}"
  display_name     = "Sales listing"
  bigquery_dataset {
    dataset = google_bigquery_dataset.sales.id
  }
}
