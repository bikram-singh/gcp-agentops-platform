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
