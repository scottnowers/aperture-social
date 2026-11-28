output "service_name" {
  value = google_cloud_run_v2_service.service.name
}

output "service_uri" {
  value = google_cloud_run_v2_service.service.uri
}

output "iap_audience" {
  description = "Audience of IAP JWTs for this service (direct Cloud Run IAP)"
  value       = "/projects/${var.project_number}/locations/${var.region}/services/${google_cloud_run_v2_service.service.name}"
}
