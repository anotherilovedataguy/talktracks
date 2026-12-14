output "sql_connection_name" {
  value       = google_sql_database_instance.main.connection_name
  description = "Use in DATABASE_URL: postgresql+psycopg://USER:PASSWORD@/DB?host=/cloudsql/<this value>"
}

output "app_service_account" {
  value = google_service_account.app.email
}

output "secret_ids" {
  value       = local.secret_ids
  description = "Containers to fill with `gcloud secrets versions add`."
}

output "service_url" {
  value = var.deploy_workloads ? google_cloud_run_v2_service.app[0].uri : null
}
