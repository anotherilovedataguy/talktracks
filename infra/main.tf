locals {
  apis = [
    "run.googleapis.com",
    "sqladmin.googleapis.com",
    "secretmanager.googleapis.com",
    "cloudscheduler.googleapis.com",
    "artifactregistry.googleapis.com",
    "aiplatform.googleapis.com",
    "bigquery.googleapis.com",
  ]

  # Secret containers only. Values are added by the owner with `gcloud secrets versions add`.
  secret_ids = {
    database_url          = "${var.name}-database-url"
    stripe_secret_key     = "${var.name}-stripe-secret-key"
    stripe_webhook_secret = "${var.name}-stripe-webhook-secret"
    stripe_price_id_seat  = "${var.name}-stripe-price-id-seat"
  }

  instance_connection = google_sql_database_instance.main.connection_name

  plain_env = {
    ENV                = "production"
    DATA_SOURCE        = var.data_source
    BQ_TABLE           = var.bq_table
    BQ_NOTES_TABLE     = var.bq_notes_table
    WRITER             = var.writer
    GEMINI_MODEL       = var.gemini_model
    GCP_PROJECT        = var.project_id
    GCP_LOCATION       = var.region
    OIDC_ISSUER        = var.oidc_issuer
    OIDC_AUDIENCE      = var.oidc_audience
    OIDC_JWKS_URL      = var.oidc_jwks_url
    APP_BASE_URL       = var.app_base_url
    MAX_ITEMS_PER_RUN  = tostring(var.max_items_per_run)
    MAX_TOKENS_PER_RUN = tostring(var.max_tokens_per_run)
    KILL_SWITCH        = var.kill_switch ? "1" : "0"
    DELIVERY_ENABLED   = var.delivery_enabled ? "1" : "0"
    STRIPE_ALLOW_LIVE  = var.stripe_allow_live ? "1" : "0"
  }

  secret_env = {
    DATABASE_URL          = local.secret_ids.database_url
    STRIPE_SECRET_KEY     = local.secret_ids.stripe_secret_key
    STRIPE_WEBHOOK_SECRET = local.secret_ids.stripe_webhook_secret
    STRIPE_PRICE_ID_SEAT  = local.secret_ids.stripe_price_id_seat
  }
}

resource "google_project_service" "apis" {
  for_each           = toset(local.apis)
  service            = each.value
  disable_on_destroy = false
}

# ---------------------------------------------------------------- identities (least privilege)
# One identity for the web service and the jobs (same code, same data access).
resource "google_service_account" "app" {
  account_id   = "${var.name}-app"
  display_name = "Talktrack app and jobs"
}

# Cloud Scheduler may only start the weekly job; it holds no other permission.
resource "google_service_account" "scheduler" {
  account_id   = "${var.name}-scheduler"
  display_name = "Talktrack scheduler"
}

resource "google_project_iam_member" "app_cloudsql" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.app.email}"
}

resource "google_project_iam_member" "app_vertex" {
  count   = var.writer == "gemini" ? 1 : 0
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.app.email}"
}

resource "google_project_iam_member" "app_bq_jobs" {
  count   = var.data_source == "bigquery" ? 1 : 0
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${google_service_account.app.email}"
}

# Read access to the one dataset that holds the feature table, not the whole project.
data "google_bigquery_table" "features" {
  count      = var.data_source == "bigquery" && var.bq_table != "" ? 1 : 0
  project    = split(".", var.bq_table)[0]
  dataset_id = split(".", var.bq_table)[1]
  table_id   = split(".", var.bq_table)[2]
}

resource "google_bigquery_table_iam_member" "app_read" {
  count      = length(data.google_bigquery_table.features)
  project    = data.google_bigquery_table.features[0].project
  dataset_id = data.google_bigquery_table.features[0].dataset_id
  table_id   = data.google_bigquery_table.features[0].table_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.app.email}"
}

# ---------------------------------------------------------------- secrets (containers only)
resource "google_secret_manager_secret" "s" {
  for_each  = local.secret_ids
  secret_id = each.value
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "app_access" {
  for_each  = google_secret_manager_secret.s
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.app.email}"
}

# ---------------------------------------------------------------- database
resource "google_sql_database_instance" "main" {
  name                = "${var.name}-pg"
  database_version    = "POSTGRES_16"
  region              = var.region
  deletion_protection = true

  settings {
    tier              = var.db_tier
    availability_type = "ZONAL" # switch to REGIONAL for high availability
    disk_autoresize   = true

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
    }
    ip_configuration {
      ipv4_enabled = true # reached only through the Cloud SQL connector; no authorized networks are added
      ssl_mode     = "ENCRYPTED_ONLY"
    }
    database_flags {
      name  = "log_min_duration_statement"
      value = "1000"
    }
    maintenance_window {
      day  = 7
      hour = 4
    }
  }
  depends_on = [google_project_service.apis]
}

resource "google_sql_database" "app" {
  name     = var.db_name
  instance = google_sql_database_instance.main.name
}

# ---------------------------------------------------------------- web service
resource "google_cloud_run_v2_service" "app" {
  count               = var.deploy_workloads ? 1 : 0
  name                = var.name
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = true

  template {
    service_account = google_service_account.app.email
    scaling {
      min_instance_count = var.min_instances
      max_instance_count = var.max_instances
    }
    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [local.instance_connection]
      }
    }
    containers {
      image = var.image
      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
      }
      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }
      dynamic "env" {
        for_each = local.plain_env
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = local.secret_env
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value
              version = "latest"
            }
          }
        }
      }
      startup_probe {
        http_get {
          path = "/readyz"
        }
        period_seconds    = 5
        failure_threshold = 6
      }
      liveness_probe {
        http_get {
          path = "/healthz"
        }
      }
    }
  }
  depends_on = [google_secret_manager_secret_iam_member.app_access, google_project_iam_member.app_cloudsql]
}

resource "google_cloud_run_v2_service_iam_member" "public" {
  count    = var.deploy_workloads && var.public_access ? 1 : 0
  name     = google_cloud_run_v2_service.app[0].name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# ---------------------------------------------------------------- jobs
resource "google_cloud_run_v2_job" "migrate" {
  count               = var.deploy_workloads ? 1 : 0
  name                = "${var.name}-migrate"
  location            = var.region
  deletion_protection = true
  template {
    template {
      service_account = google_service_account.app.email
      max_retries     = 0
      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [local.instance_connection]
        }
      }
      containers {
        image   = var.image
        command = ["talktrack"]
        args    = ["db", "upgrade"]
        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }
        env {
          name  = "ENV"
          value = "production"
        }
        env {
          name = "DATABASE_URL"
          value_source {
            secret_key_ref {
              secret  = local.secret_ids.database_url
              version = "latest"
            }
          }
        }
      }
    }
  }
  depends_on = [google_secret_manager_secret_iam_member.app_access]
}

resource "google_cloud_run_v2_job" "weekly" {
  count               = var.deploy_workloads ? 1 : 0
  name                = "${var.name}-weekly"
  location            = var.region
  deletion_protection = true
  template {
    template {
      service_account = google_service_account.app.email
      max_retries     = 1
      timeout         = "1800s"
      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [local.instance_connection]
        }
      }
      containers {
        image   = var.image
        command = ["talktrack"]
        args    = ["scheduled-run"]
        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }
        dynamic "env" {
          for_each = local.plain_env
          content {
            name  = env.key
            value = env.value
          }
        }
        dynamic "env" {
          for_each = local.secret_env
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = env.value
                version = "latest"
              }
            }
          }
        }
      }
    }
  }
  depends_on = [google_secret_manager_secret_iam_member.app_access, google_project_iam_member.app_cloudsql]
}

# ---------------------------------------------------------------- schedule
resource "google_cloud_run_v2_job_iam_member" "scheduler_runs_weekly" {
  count    = var.deploy_workloads ? 1 : 0
  name     = google_cloud_run_v2_job.weekly[0].name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

resource "google_cloud_scheduler_job" "weekly" {
  count     = var.deploy_workloads ? 1 : 0
  name      = "${var.name}-weekly"
  region    = var.region
  schedule  = var.weekly_schedule
  time_zone = var.schedule_time_zone

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.weekly[0].name}:run"
    oauth_token {
      service_account_email = google_service_account.scheduler.email
    }
  }
  depends_on = [google_project_service.apis]
}
