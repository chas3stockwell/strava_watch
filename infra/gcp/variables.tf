variable "project_id" {
  type        = string
  description = "GCP project ID."
}

variable "image" {
  type        = string
  description = "Container image for Cloud Run (Artifact Registry or GHCR)."
}

variable "name_prefix" {
  type        = string
  default     = "strava-watch"
  description = "Prefix for resource names."
}

variable "github_repository" {
  type        = string
  default     = "chas3stockwell/strava_watch"
  description = "GitHub repository allowed to impersonate the deploy service account via WIF."
}

variable "lb_domain" {
  type        = string
  default     = ""
  description = "Optional domain for a Google-managed TLS certificate. Leave empty for HTTP-only."
}

locals {
  # routing.py region IDs mapped onto GCP regions.
  regions = {
    "us-east-1"      = "us-east1"
    "eu-central-1"   = "europe-west3"
    "ap-northeast-1" = "asia-northeast1"
  }
}
