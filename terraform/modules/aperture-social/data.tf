# --- Database -----------------------------------------------------------------

module "database" {
  source = "./modules/cloud-sql"

  create_instance = var.database.create
  name            = var.database.create ? "${var.name}-pg-${var.region}" : var.database.instance_name
  project_id      = local.db_project_id
  region          = var.region
  tier            = var.database.tier
  database        = var.database.name
  private_network = var.network
  labels          = local.labels

  encryption_key_name = local.keys.database
  deletion_protection = var.deletion_protection

  dba_account_id           = "sa-${var.name}-dba"
  dba_project_id           = var.project_id
  dba_members              = var.database.dba_members
  runtime_service_accounts = values(local.runtime_sas)

  depends_on = [
    google_project_service.db,
    google_kms_crypto_key_iam_member.cloudsql,
    google_service_account.runtime,
  ]
}

# --- Media bucket -------------------------------------------------------------
# Private, encrypted with the data key. Instagram and Facebook fetch media through
# short-lived signed URLs, which work with public access prevention.

resource "google_storage_bucket" "media" {
  project  = var.project_id
  name     = "${var.project_id}-${var.name}-media"
  location = var.region
  labels   = local.labels

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  encryption {
    default_kms_key_name = local.keys.storage
  }

  # Uploads that were started and never finished.
  lifecycle_rule {
    condition {
      age = 7
    }
    action {
      type = "AbortIncompleteMultipartUpload"
    }
  }

  depends_on = [google_kms_crypto_key_iam_member.storage]
}

resource "google_storage_bucket_iam_member" "media" {
  for_each = local.runtime_sas
  bucket   = google_storage_bucket.media.name
  role     = "roles/storage.objectUser"
  member   = "serviceAccount:${each.value}"

  depends_on = [google_service_account.runtime]
}

# Signed URLs are signed through IAM (signBlob), so no key file exists. Each
# service account may sign only as itself.
resource "google_service_account_iam_member" "self_sign" {
  for_each           = local.runtime_sas
  service_account_id = "projects/${var.project_id}/serviceAccounts/${each.value}"
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:${each.value}"

  depends_on = [google_service_account.runtime]
}

# --- Developer app credentials ------------------------------------------------
# Secret shells only. Values never pass through Terraform or its state: an
# operator adds them over stdin, e.g.
#   gcloud secrets versions add <secret> --project=<project> --data-file=-

locals {
  platform_secrets = {
    x    = ["x-client-id", "x-client-secret"]
    meta = ["meta-app-id", "meta-app-secret", "meta-login-config-id"]
  }
  secret_ids = toset(flatten([
    for platform, names in local.platform_secrets :
    [for n in names : "${var.name}-${n}"] if contains(var.enabled_platforms, platform)
  ]))
  secret_grants = { for pair in setproduct(local.secret_ids, keys(local.runtime_sas)) :
  "${pair[0]}/${pair[1]}" => { secret = pair[0], sa = local.runtime_sas[pair[1]] } }
}

resource "google_secret_manager_secret" "platform" {
  for_each = local.secret_ids

  project   = var.project_id
  secret_id = each.value
  labels    = local.labels

  replication {
    user_managed {
      replicas {
        location = var.region
        customer_managed_encryption {
          kms_key_name = local.keys.secrets
        }
      }
    }
  }

  depends_on = [google_project_service.app, google_kms_crypto_key_iam_member.secrets]
}

resource "google_secret_manager_secret_iam_member" "platform" {
  for_each  = local.secret_grants
  project   = var.project_id
  secret_id = google_secret_manager_secret.platform[each.value.secret].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${each.value.sa}"

  depends_on = [google_service_account.runtime]
}

# --- Database bootstrap -------------------------------------------------------
# Granting roles on a new database needs the built-in postgres user once.
# scripts/db-bootstrap.sh sets a throwaway password, hands it to the bootstrap
# job through this secret, then destroys the version and scrambles the password.

resource "google_secret_manager_secret" "db_bootstrap" {
  project   = var.project_id
  secret_id = "${var.name}-db-bootstrap"
  labels    = local.labels

  replication {
    user_managed {
      replicas {
        location = var.region
        customer_managed_encryption {
          kms_key_name = local.keys.secrets
        }
      }
    }
  }

  depends_on = [google_project_service.app, google_kms_crypto_key_iam_member.secrets]
}

resource "google_secret_manager_secret_iam_member" "db_bootstrap" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.db_bootstrap.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${module.database.dba_service_account}"
}
