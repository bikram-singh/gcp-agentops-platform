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

resource "google_project_service" "healthcare" {
  project            = var.project_id
  service            = "healthcare.googleapis.com"
  disable_on_destroy = false
}
resource "google_healthcare_dataset" "ds" {
  project    = var.project_id
  name       = "health-${random_id.suffix.hex}"
  location   = var.region
  depends_on = [google_project_service.healthcare]
}
resource "google_healthcare_fhir_store" "fhir" {
  name                  = "fhir-${random_id.suffix.hex}"
  dataset               = google_healthcare_dataset.ds.id
  version               = "R4"
  enable_update_create  = false
  labels                = { app = "agentops" }
}
resource "google_service_account" "reader" {
  project      = var.project_id
  account_id   = "fhir-reader-${random_id.suffix.hex}"
  display_name = "FHIR reader"
}
resource "google_healthcare_fhir_store_iam_member" "reader" {
  fhir_store_id = google_healthcare_fhir_store.fhir.id
  role          = "roles/healthcare.fhirResourceReader"
  member        = "serviceAccount:${google_service_account.reader.email}"
}
