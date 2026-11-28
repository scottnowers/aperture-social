# Cloud Run job run on demand by an operator (database bootstrap, migrations).

terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.34"
    }
  }
}

variable "name" {
  type = string
}

variable "project_id" {
  type = string
}

variable "region" {
  type = string
}

variable "service_account_email" {
  type        = string
  description = "Identity the job runs as"
}

variable "image" {
  type = string
}

variable "args" {
  type        = list(string)
  description = "Replaces the image's default command"
}

variable "env_vars" {
  type    = map(string)
  default = {}
}

variable "vpc_direct_subnet" {
  type        = string
  description = "Subnet for Direct VPC egress, as projects/*/regions/*/subnetworks/*"
}

variable "encryption_key" {
  type        = string
  description = "Customer-managed key for the job, or null for Google-managed encryption"
  default     = null
}

variable "labels" {
  type    = map(string)
  default = {}
}

variable "deletion_protection" {
  type    = bool
  default = true
}

resource "google_cloud_run_v2_job" "job" {
  name     = var.name
  location = var.region
  project  = var.project_id
  labels   = var.labels

  deletion_protection = var.deletion_protection

  template {
    labels      = var.labels
    task_count  = 1
    parallelism = 1

    template {
      service_account = var.service_account_email
      encryption_key  = var.encryption_key
      timeout         = "600s"
      max_retries     = 0

      vpc_access {
        egress = "PRIVATE_RANGES_ONLY"
        network_interfaces {
          subnetwork = var.vpc_direct_subnet
        }
      }

      containers {
        image = var.image
        args  = var.args

        resources {
          limits = {
            cpu    = "1"
            memory = "512Mi"
          }
        }

        dynamic "env" {
          for_each = var.env_vars
          content {
            name  = env.key
            value = env.value
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [client, client_version]
  }
}

output "job_name" {
  value = google_cloud_run_v2_job.job.name
}
