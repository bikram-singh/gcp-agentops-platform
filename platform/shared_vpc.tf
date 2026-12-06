# Optional: a second sandbox project that acts as the Shared VPC SERVICE project (the sandbox project is the HOST).
# Leave service_project_id empty to keep the Shared VPC (host + service project) chip switched off.
# The attachment of the two projects is a one-time manual step, see docs/shared-vpc-setup.md.
variable "service_project_id" {
  description = "Shared VPC service project (empty = feature off)."
  type        = string
  default     = ""
}

resource "google_project_iam_member" "ui_service_owner" {
  count   = var.service_project_id == "" ? 0 : 1
  project = var.service_project_id
  role    = "roles/owner"
  member  = "serviceAccount:${google_service_account.ui.email}"
}
