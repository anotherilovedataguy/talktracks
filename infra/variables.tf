variable "project_id" {
  description = "GCP project that will host Talktrack."
  type        = string
}

variable "region" {
  type    = string
  default = "us-central1"
}

variable "name" {
  description = "Prefix for resource names."
  type        = string
  default     = "talktrack"
}

variable "image" {
  description = "Container image to run, e.g. us-central1-docker.pkg.dev/PROJECT/talktrack/talktrack:TAG. Build and push it yourself; Terraform does not build images."
  type        = string
}

variable "deploy_workloads" {
  description = "Two-step rollout. false: create APIs, database, service accounts and empty secret containers. true: also create the Cloud Run service, jobs and scheduler (needs every secret to have a version first)."
  type        = bool
  default     = false
}

variable "public_access" {
  description = "Allow unauthenticated network access to the Cloud Run URL. The app enforces its own sign-in (API key or OIDC), so browsers need this to be true at go-live. Keep false until auth is configured."
  type        = bool
  default     = false
}

variable "db_tier" {
  description = "Cloud SQL machine tier. db-f1-micro is for trials; use db-g1-small or larger for customers."
  type        = string
  default     = "db-g1-small"
}

variable "db_name" {
  type    = string
  default = "talktrack"
}

variable "db_user" {
  description = "Database user the app connects as. Terraform does NOT create it (its password would land in state); see docs/GO_LIVE_CHECKLIST.md."
  type        = string
  default     = "talktrack_app"
}

variable "min_instances" {
  type    = number
  default = 0
}

variable "max_instances" {
  type    = number
  default = 3
}

variable "oidc_issuer" {
  description = "Issuer URL of your identity provider."
  type        = string
  default     = ""
}

variable "oidc_audience" {
  type    = string
  default = ""
}

variable "oidc_jwks_url" {
  type    = string
  default = ""
}

variable "app_base_url" {
  description = "Public https URL users will use (your domain once mapped)."
  type        = string
  default     = ""
}

variable "data_source" {
  description = "synthetic | csv | bigquery. Per-tenant data connectors are phase 2: this is deployment-wide."
  type        = string
  default     = "synthetic"
}

variable "bq_table" {
  type    = string
  default = ""
}

variable "bq_notes_table" {
  type    = string
  default = ""
}

variable "writer" {
  description = "template | gemini"
  type        = string
  default     = "template"
}

variable "gemini_model" {
  description = "Pin an exact model version."
  type        = string
  default     = "gemini-2.5-flash"
}

variable "max_items_per_run" {
  type    = number
  default = 200
}

variable "max_tokens_per_run" {
  type    = number
  default = 400000
}

variable "kill_switch" {
  description = "Global kill switch: when true, no run produces output."
  type        = bool
  default     = false
}

variable "delivery_enabled" {
  description = "Allow the scheduled job to send to Slack/email. Off until you have reviewed the delivery settings."
  type        = bool
  default     = false
}

variable "stripe_allow_live" {
  description = "Permit live Stripe keys. Leave false until the go-live checklist is done."
  type        = bool
  default     = false
}

variable "weekly_schedule" {
  description = "Cron for the weekly run (Cloud Scheduler syntax)."
  type        = string
  default     = "0 11 * * 1"
}

variable "schedule_time_zone" {
  type    = string
  default = "America/Chicago"
}
