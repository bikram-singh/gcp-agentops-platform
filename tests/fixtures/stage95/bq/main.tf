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

resource "google_project_service" "bigquery" {
  project            = var.project_id
  service            = "bigquery.googleapis.com"
  disable_on_destroy = false
}
resource "google_bigquery_dataset" "raw" {
  project                    = var.project_id
  dataset_id                 = "raw_${random_id.suffix.hex}"
  location                   = var.region
  delete_contents_on_destroy = true
  labels                     = { app = "agentops" }
  depends_on                 = [google_project_service.bigquery]
}
resource "google_bigquery_dataset" "curated" {
  project                    = var.project_id
  dataset_id                 = "curated_${random_id.suffix.hex}"
  location                   = var.region
  delete_contents_on_destroy = true
  labels                     = { app = "agentops" }
  depends_on                 = [google_project_service.bigquery]
}
resource "google_bigquery_table" "orders" {
  project             = var.project_id
  dataset_id          = google_bigquery_dataset.raw.dataset_id
  table_id            = "orders"
  deletion_protection = var.deletion_protection
  labels              = { app = "agentops" }
  schema = jsonencode([
    { name = "order_id", type = "STRING", mode = "REQUIRED" },
    { name = "customer_id", type = "STRING", mode = "NULLABLE" },
    { name = "amount", type = "FLOAT", mode = "NULLABLE" },
    { name = "created_at", type = "TIMESTAMP", mode = "NULLABLE" }
  ])
  time_partitioning {
    type  = "DAY"
    field = "created_at"
  }
  clustering = ["customer_id"]
}
resource "google_bigquery_table" "orders_view" {
  project             = var.project_id
  dataset_id          = google_bigquery_dataset.curated.dataset_id
  table_id            = "orders_view"
  deletion_protection = var.deletion_protection
  labels              = { app = "agentops" }
  view {
    query          = "SELECT order_id, customer_id, amount, created_at FROM `${var.project_id}.${google_bigquery_dataset.raw.dataset_id}.${google_bigquery_table.orders.table_id}`"
    use_legacy_sql = false
  }
}
resource "google_bigquery_dataset_access" "authorized_view" {
  project    = var.project_id
  dataset_id = google_bigquery_dataset.raw.dataset_id
  view {
    project_id = var.project_id
    dataset_id = google_bigquery_dataset.curated.dataset_id
    table_id   = google_bigquery_table.orders_view.table_id
  }
}
resource "google_bigquery_routine" "net_amount" {
  project         = var.project_id
  dataset_id      = google_bigquery_dataset.curated.dataset_id
  routine_id      = "net_amount"
  routine_type    = "SCALAR_FUNCTION"
  language        = "SQL"
  definition_body = "amount * 0.82"
  arguments {
    name      = "amount"
    data_type = jsonencode({ typeKind = "FLOAT64" })
  }
  return_type = jsonencode({ typeKind = "FLOAT64" })
}
