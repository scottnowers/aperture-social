# Aperture Social: a self-hosted social media planner and scheduler, installed
# into an existing project on an existing VPC. Everything a person can reach is
# behind IAP; data stores are private and encrypted with customer-managed keys:
# the module's own, or the caller's (var.kms).

locals {
  db_project_id = coalesce(var.database.project_id, var.project_id)
  labels        = merge({ app = var.name, managed-by = "terraform" }, var.labels)

  # The "app" identity runs the API: it holds the database, key and bucket
  # access. The pages run as "web", which can do nothing but call the API.
  app_sa_id     = "sa-${var.name}-app"
  web_sa_id     = "sa-${var.name}-web"
  worker_sa_id  = "sa-${var.name}-worker"
  invoker_sa_id = "sa-${var.name}-invoker"
  # Static (known at plan time), so they can key for_each.
  app_sa_email    = "${local.app_sa_id}@${var.project_id}.iam.gserviceaccount.com"
  worker_sa_email = "${local.worker_sa_id}@${var.project_id}.iam.gserviceaccount.com"
  runtime_sas     = { app = local.app_sa_email, worker = local.worker_sa_email }
}

data "google_project" "app" {
  project_id = var.project_id
}

data "google_project" "db" {
  project_id = local.db_project_id
}

resource "google_project_service" "app" {
  for_each = toset([
    "cloudkms.googleapis.com",
    "cloudscheduler.googleapis.com",
    "cloudtasks.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "iap.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "sqladmin.googleapis.com", # the Cloud SQL connector calls it from the app project
    "storage.googleapis.com",
  ])

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_project_service" "db" {
  for_each = toset([
    "compute.googleapis.com",
    "servicenetworking.googleapis.com",
    "sqladmin.googleapis.com",
  ])

  project            = local.db_project_id
  service            = each.value
  disable_on_destroy = false
}
