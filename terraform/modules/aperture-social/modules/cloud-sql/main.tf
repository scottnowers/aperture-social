# Cloud SQL for PostgreSQL: private IP only, IAM authentication only, CMEK.
# Creates a dedicated instance, or adds a database and IAM users to an existing one.
#
# Two kinds of identity, never mixed:
#   DBA      owns schema and migrations; operators impersonate it
#   runtime  the app's service accounts; data access only
# Postgres-level roles and grants are applied by scripts/db-bootstrap.sh,
# because Terraform cannot reach a private-IP instance.

terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.34"
    }
    time = {
      source  = "hashicorp/time"
      version = ">= 0.12"
    }
  }
}

locals {
  dba_project_id = coalesce(var.dba_project_id, var.project_id)
  # Static (known at plan time) so it can key for_each; equals the SA's email.
  dba_email = "${var.dba_account_id}@${local.dba_project_id}.iam.gserviceaccount.com"
  # Cloud SQL IAM user names drop the ".gserviceaccount.com" suffix.
  db_user = { for email in concat([local.dba_email], var.runtime_service_accounts) :
  email => trimsuffix(email, ".gserviceaccount.com") }

  instance = var.create_instance ? google_sql_database_instance.this[0] : data.google_sql_database_instance.existing[0]
}

resource "google_sql_database_instance" "this" {
  count = var.create_instance ? 1 : 0

  name                = var.name
  project             = var.project_id
  region              = var.region
  database_version    = var.database_version
  deletion_protection = var.deletion_protection
  encryption_key_name = var.encryption_key_name

  settings {
    edition           = "ENTERPRISE"
    tier              = var.tier
    availability_type = var.availability_type
    disk_type         = "PD_SSD"
    disk_size         = var.disk_size_gb
    disk_autoresize   = true
    user_labels       = var.labels

    ip_configuration {
      ipv4_enabled    = false
      private_network = var.private_network
      ssl_mode        = "ENCRYPTED_ONLY"
    }

    database_flags {
      name  = "cloudsql.iam_authentication"
      value = "on"
    }

    backup_configuration {
      enabled                        = true
      start_time                     = "09:00" # UTC
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7
      backup_retention_settings {
        retained_backups = 7
      }
    }

    maintenance_window {
      day          = 7 # Sunday
      hour         = 10
      update_track = "stable"
    }

    insights_config {
      query_insights_enabled  = true
      record_application_tags = true
      record_client_address   = false
    }
  }

  lifecycle {
    # Disk grows on its own (disk_autoresize); don't fight it.
    ignore_changes = [settings[0].disk_size]
  }
}

# An existing instance must already have private IP and cloudsql.iam_authentication on.
data "google_sql_database_instance" "existing" {
  count   = var.create_instance ? 0 : 1
  name    = var.name
  project = var.project_id
}

resource "google_sql_database" "this" {
  name     = var.database
  project  = var.project_id
  instance = local.instance.name
}

# --- DBA identity ---------------------------------------------------------

resource "google_service_account" "dba" {
  project      = local.dba_project_id
  account_id   = var.dba_account_id
  display_name = "Postgres DBA (migrations, admin) for ${var.database}"
}

# Operators mint short-lived tokens for the DBA SA. Scoped to this SA only.
resource "google_service_account_iam_member" "dba_impersonators" {
  for_each           = toset(var.dba_members)
  service_account_id = google_service_account.dba.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = each.value
}

# --- Cloud SQL IAM access (connect + IAM login) ---------------------------

resource "google_project_iam_member" "client" {
  depends_on = [google_service_account.dba]
  for_each   = local.db_user
  project    = var.project_id
  role       = "roles/cloudsql.client"
  member     = "serviceAccount:${each.key}"
}

resource "google_project_iam_member" "instance_user" {
  depends_on = [google_service_account.dba]
  for_each   = local.db_user
  project    = var.project_id
  role       = "roles/cloudsql.instanceUser"
  member     = "serviceAccount:${each.key}"
}

# The DBA can also read instance metadata (e.g. the private IP for a tunnel).
resource "google_project_iam_member" "dba_viewer" {
  depends_on = [google_service_account.dba]
  project    = var.project_id
  role       = "roles/cloudsql.viewer"
  member     = "serviceAccount:${local.dba_email}"
}

# Cloud SQL needs a moment after cloudsql.iam_authentication is enabled before
# the first IAM user insert succeeds; without this it fails with
# `role "cloudsqliamserviceaccount" does not exist`.
resource "time_sleep" "wait_for_iam_auth" {
  depends_on      = [google_sql_database_instance.this]
  create_duration = var.create_instance ? "120s" : "0s"
}

resource "google_sql_user" "iam" {
  for_each = local.db_user
  project  = var.project_id
  instance = local.instance.name
  name     = each.value
  type     = "CLOUD_IAM_SERVICE_ACCOUNT"

  depends_on = [time_sleep.wait_for_iam_auth, google_service_account.dba]
}
