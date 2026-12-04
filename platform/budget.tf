# Optional budget alert on the sandbox project. Off unless var.billing_account_id is set.
# The person running terraform apply needs the Billing Account Administrator role (or Billing Account Costs Manager) on that account.
# If apply says the Billing Budgets API needs a quota project, run once: $env:USER_PROJECT_OVERRIDE="true"; $env:GOOGLE_BILLING_PROJECT="<platform project id>"
# The amount is in the billing account's own currency (rupees for an Indian account), so no currency is written here.

variable "billing_account_id" {
  description = "Billing account id (like 012345-6789AB-CDEF01) to create a sandbox budget alert on. Empty means no budget."
  type        = string
  default     = ""
}

variable "budget_amount" {
  description = "Monthly budget for the sandbox project, in the billing account's currency."
  type        = number
  default     = 1000
}

variable "budget_alert_email" {
  description = "Email that receives the budget alerts at 50, 90 and 100 percent."
  type        = string
  default     = ""
}

locals {
  budget_on = var.billing_account_id != "" && var.budget_alert_email != ""
}

resource "google_project_service" "budget_apis" {
  for_each           = local.budget_on ? toset(["billingbudgets.googleapis.com", "monitoring.googleapis.com"]) : toset([])
  project            = var.project_id
  service            = each.key
  disable_on_destroy = false
}

resource "google_monitoring_notification_channel" "budget_email" {
  count        = local.budget_on ? 1 : 0
  project      = var.project_id
  display_name = "AgentOps sandbox budget"
  type         = "email"
  labels       = { email_address = var.budget_alert_email }
  depends_on   = [google_project_service.budget_apis]
}

data "google_project" "sandbox" {
  count      = local.budget_on ? 1 : 0
  project_id = var.sandbox_project_id
}

resource "google_billing_budget" "sandbox" {
  count           = local.budget_on ? 1 : 0
  billing_account = var.billing_account_id
  display_name    = "AgentOps sandbox"

  budget_filter {
    projects = ["projects/${data.google_project.sandbox[0].number}"]
  }
  amount {
    specified_amount {
      units = tostring(var.budget_amount)
    }
  }
  threshold_rules { threshold_percent = 0.5 }
  threshold_rules { threshold_percent = 0.9 }
  threshold_rules { threshold_percent = 1.0 }
  all_updates_rule {
    monitoring_notification_channels = [google_monitoring_notification_channel.budget_email[0].id]
    disable_default_iam_recipients   = false
  }
  depends_on = [google_project_service.budget_apis]
}
