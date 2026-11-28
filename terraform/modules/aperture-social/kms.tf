# Customer-managed keys. Two, because they do different jobs:
#   data    lets Google's services (Cloud SQL, Cloud Storage, Secret Manager)
#           encrypt at rest; disabling it shuts the whole install down
#   tokens  used by the app itself to encrypt connected-account tokens before
#           they are stored, so a database dump alone is useless
# Software protection, 90-day rotation; old versions stay enabled so existing
# data stays readable. Key rings and keys cannot be deleted, so they are never
# destroyed.
#
# With var.kms.create = false the data key is not made: the database, bucket
# and secrets use the caller's keys, and only `tokens` is created here.

locals {
  own_keys = var.kms.create ? toset(["data", "tokens"]) : toset(["tokens"])
  keys = {
    database = var.kms.create ? google_kms_crypto_key.this["data"].id : var.kms.database
    storage  = var.kms.create ? google_kms_crypto_key.this["data"].id : var.kms.storage
    secrets  = var.kms.create ? google_kms_crypto_key.this["data"].id : var.kms.secrets
    tokens   = google_kms_crypto_key.this["tokens"].id
    run      = var.kms.run
  }
}

resource "google_kms_key_ring" "this" {
  project  = var.project_id
  name     = "${var.name}-${var.region}"
  location = var.region

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.app]
}

resource "google_kms_crypto_key" "this" {
  for_each = local.own_keys

  name            = each.value
  key_ring        = google_kms_key_ring.this.id
  rotation_period = "7776000s" # 90 days
  labels          = local.labels

  lifecycle {
    prevent_destroy = true
  }
}

# --- Google service agents that encrypt on our behalf with the data key --------

resource "google_project_service_identity" "sqladmin" {
  provider = google-beta
  project  = local.db_project_id
  service  = "sqladmin.googleapis.com"

  depends_on = [google_project_service.db]
}

resource "google_project_service_identity" "secretmanager" {
  provider = google-beta
  project  = var.project_id
  service  = "secretmanager.googleapis.com"

  depends_on = [google_project_service.app]
}

data "google_storage_project_service_account" "app" {
  project = var.project_id

  depends_on = [google_project_service.app]
}

# Members are built from project numbers, not the identity resources, so a
# grant is never replaced (which would briefly cut the service off from its key).
resource "google_kms_crypto_key_iam_member" "cloudsql" {
  count         = var.kms.create ? 1 : 0
  crypto_key_id = google_kms_crypto_key.this["data"].id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:service-${data.google_project.db.number}@gcp-sa-cloud-sql.iam.gserviceaccount.com"
  depends_on    = [google_project_service_identity.sqladmin]
}

resource "google_kms_crypto_key_iam_member" "secrets" {
  count         = var.kms.create ? 1 : 0
  crypto_key_id = google_kms_crypto_key.this["data"].id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:service-${data.google_project.app.number}@gcp-sa-secretmanager.iam.gserviceaccount.com"
  depends_on    = [google_project_service_identity.secretmanager]
}

resource "google_kms_crypto_key_iam_member" "storage" {
  count         = var.kms.create ? 1 : 0
  crypto_key_id = google_kms_crypto_key.this["data"].id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:${data.google_storage_project_service_account.app.email_address}"
}

# The app and worker wrap and unwrap token data keys themselves.
resource "google_kms_crypto_key_iam_member" "tokens" {
  for_each      = local.runtime_sas
  crypto_key_id = google_kms_crypto_key.this["tokens"].id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:${each.value}"
  depends_on    = [google_service_account.runtime]
}
