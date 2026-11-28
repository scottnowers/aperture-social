# Cloud Run service running as a given service account, with optional direct IAP and
# Direct VPC egress.

terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.34"
    }
    google-beta = {
      source  = "hashicorp/google-beta"
      version = ">= 6.34"
    }
  }
}

resource "google_cloud_run_v2_service" "service" {
  # iap_enabled is beta-only in the 6.x provider; google-beta works on 6.x and later.
  provider = google-beta

  name     = var.name
  location = var.region
  project  = var.project_id
  ingress  = var.ingress
  labels   = var.labels

  deletion_protection = var.deletion_protection

  # Google IAP directly on the service (no load balancer): every ingress path,
  # run.app and domain mappings alike, requires an allowed Google identity.
  iap_enabled = var.iap_enabled

  template {
    service_account = var.service_account_email
    labels          = var.labels
    encryption_key  = var.encryption_key

    scaling {
      min_instance_count = var.min_instances
      max_instance_count = var.max_instances
    }

    # Direct VPC egress (no connector, no cost) into a Shared VPC subnet, so
    # the service can reach private IPs such as Cloud SQL.
    dynamic "vpc_access" {
      for_each = var.vpc_direct_subnet != null ? [1] : []
      content {
        egress = var.vpc_egress
        network_interfaces {
          subnetwork = var.vpc_direct_subnet
          tags       = var.vpc_network_tags
        }
      }
    }

    containers {
      name  = var.name
      image = var.image

      resources {
        cpu_idle          = true
        startup_cpu_boost = true
        limits = {
          cpu    = var.cpu
          memory = var.memory
        }
      }

      dynamic "env" {
        for_each = var.env_vars
        content {
          name  = env.key
          value = env.value
        }
      }

      ports {
        container_port = var.container_port
      }

      startup_probe {
        http_get {
          path = var.health_check_path
        }
        initial_delay_seconds = 0
        period_seconds        = 5
        failure_threshold     = 6
      }
    }
  }

  lifecycle {
    ignore_changes = [
      client,
      client_version,
      # Service-level scaling (manual/min counts) is defaulted by the API;
      # per-revision scaling lives in template.scaling and is still managed.
      scaling,
    ]
  }
}

# --- IAP --------------------------------------------------------------------

# IAP's service agent invokes the service on behalf of authenticated users.
resource "google_cloud_run_v2_service_iam_member" "iap_invoker" {
  count    = var.iap_enabled ? 1 : 0
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.service.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:service-${var.project_number}@gcp-sa-iap.iam.gserviceaccount.com"
}

# Who may pass IAP (users, groups, domains, service accounts).
resource "google_iap_web_cloud_run_service_iam_member" "access" {
  for_each               = var.iap_enabled ? toset(var.iap_members) : toset([])
  project                = var.project_id
  location               = var.region
  cloud_run_service_name = google_cloud_run_v2_service.service.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value
}

# Narrow invokers (the Cloud Scheduler / Cloud Tasks identity for the worker).
resource "google_cloud_run_v2_service_iam_member" "invoker" {
  for_each = toset(var.invoker_members)
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.service.name
  role     = "roles/run.invoker"
  member   = each.value
}
