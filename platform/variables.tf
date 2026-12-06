variable "project_id" {
  description = "The platform project (not the sandbox)."
  type        = string
  default     = "gcp-agentops-platform"
}

variable "region" {
  type    = string
  default = "asia-south1"
}

variable "github_repo" {
  description = "GitHub repository allowed to authenticate through Workload Identity Federation (owner/name)."
  type        = string
  default     = "bikram-singh/gcp-agentops-platform"
}

variable "labels" {
  type    = map(string)
  default = { app = "agentops" }
}

# ---- Hosted UI (Cloud Run + IAP + load balancer), see docs/hosting.md ----
variable "sandbox_project_id" {
  description = "Project the hosted UI is allowed to deploy into (never the platform project)."
  type        = string
  default     = "gcp-agentops-sandbox"
}

variable "ui_domain" {
  description = "Public host name of the UI. DNS: one A record pointing at the load balancer IP."
  type        = string
  default     = "agentops.gcpcloudhub.in"
}

variable "ui_image" {
  description = "Container image of the UI (build and push it first)."
  type        = string
  default     = "asia-south1-docker.pkg.dev/gcp-agentops-platform/agentops/ui:v61"
}

variable "ui_allowed_users" {
  description = "Google accounts (in your organization) that may sign in to the UI."
  type        = list(string)
  default     = ["admin@gcpcloudhub.in", "public@gcpcloudhub.in"]
}

variable "ui_max_monthly_usd" {
  description = "Cost cap the deploy guard enforces for hosted runs."
  type        = number
  default     = 275
}

variable "ui_cpu" {
  type    = string
  default = "1"
}

variable "ui_memory" {
  type    = string
  default = "2Gi"
}

