# --- Identities ---------------------------------------------------------------

resource "google_service_account" "runtime" {
  for_each = {
    app    = { id = local.app_sa_id, name = "${var.name} API" }
    worker = { id = local.worker_sa_id, name = "${var.name} worker (publishing and scheduled jobs)" }
  }

  project      = var.project_id
  account_id   = each.value.id
  display_name = each.value.name

  depends_on = [google_project_service.app]
}

# Identity Cloud Scheduler and Cloud Tasks present to the worker. It can do
# nothing except invoke that one service.
resource "google_service_account" "invoker" {
  project      = var.project_id
  account_id   = local.invoker_sa_id
  display_name = "${var.name} scheduler and task invoker"

  depends_on = [google_project_service.app]
}

# The pages. No access to data: its one permission is to call the API.
resource "google_service_account" "web" {
  project      = var.project_id
  account_id   = local.web_sa_id
  display_name = "${var.name} web pages"

  depends_on = [google_project_service.app]
}

resource "google_project_service_identity" "iap" {
  provider = google-beta
  project  = var.project_id
  service  = "iap.googleapis.com"

  depends_on = [google_project_service.app]
}

# --- Services -----------------------------------------------------------------

locals {
  # Cloud Run takes projects/*/regions/*/subnetworks/*, not a full self link.
  subnetwork = trimprefix(var.subnetwork, "https://www.googleapis.com/compute/v1/")

  worker_name = "${var.name}-worker-${var.region}"
  web_name    = "${var.name}-app-${var.region}" # what people open; the name predates the split
  api_name    = "${var.name}-api-${var.region}"
  agents_name = "${var.name}-agents-${var.region}"
  agents      = var.agents_domain != null
  links_name  = "${var.name}-go-${var.region}"
  links       = var.links_domain != null
  # Cloud Run's deterministic URL, so services can name each other without a cycle.
  run_suffix = "${data.google_project.app.number}.${var.region}.run.app"

  common_env = {
    APP_NAME                 = var.name
    GCP_PROJECT              = var.project_id
    GCP_REGION               = var.region
    ENABLED_PLATFORMS        = join(",", sort(tolist(var.enabled_platforms)))
    PUBLIC_URL               = "https://${var.domain}"
    AGENTS_URL               = local.agents ? "https://${var.agents_domain}" : ""
    LINKS_URL                = local.links ? "https://${var.links_domain}" : ""
    INSTANCE_CONNECTION_NAME = module.database.connection_name
    INSTANCE_IP_TYPE         = "PRIVATE"
    DB_NAME                  = module.database.database
    MEDIA_BUCKET             = google_storage_bucket.media.name
    TOKENS_KMS_KEY           = local.keys.tokens
    SECRET_PREFIX            = var.name
    TASKS_QUEUE              = var.publish_queue ? google_cloud_tasks_queue.publish[0].id : ""
    TASKS_INVOKER            = google_service_account.invoker.email
    PLATFORM_APP_NAME        = var.platform_app_name
    WORKER_URL               = "https://${local.worker_name}-${local.run_suffix}"
  }

  db_users = { for k, email in local.runtime_sas : k => trimsuffix(email, ".gserviceaccount.com") }
  dba_user = trimsuffix(module.database.dba_service_account, ".gserviceaccount.com")
}

# The pages (Next.js). IAP sits directly on the service, so every path, on the
# run.app URL and the custom domain alike, needs an allowed Google identity.
# It holds no data and no secrets: it renders pages and passes requests to the API.
module "web" {
  source = "./modules/cloud-run-service"

  name                  = local.web_name
  service_account_email = google_service_account.web.email
  project_id            = var.project_id
  project_number        = data.google_project.app.number
  region                = var.region
  image                 = var.web_image
  labels                = local.labels
  deletion_protection   = var.deletion_protection
  encryption_key        = local.keys.run

  iap_enabled = true
  iap_members = var.access_members

  max_instances = 3

  env_vars = {
    API_URL = "https://${local.api_name}-${local.run_suffix}"
  }

  depends_on = [google_project_service.app, google_project_service_identity.iap]
}

# This service was the whole app before the pages moved out of the API image.
moved {
  from = module.app
  to   = module.web
}

# The API. Only the web service may call it (Cloud Run IAM), and it still
# verifies who the person is from IAP's signed header, which the web service
# passes through: the audience is the web service's, where IAP sits.
module "api" {
  source = "./modules/cloud-run-service"

  name                  = local.api_name
  service_account_email = google_service_account.runtime["app"].email
  project_id            = var.project_id
  project_number        = data.google_project.app.number
  region                = var.region
  image                 = var.image
  labels                = local.labels
  deletion_protection   = var.deletion_protection
  encryption_key        = local.keys.run

  invoker_members = ["serviceAccount:${google_service_account.web.email}"]

  vpc_direct_subnet = local.subnetwork
  max_instances     = 3

  env_vars = merge(local.common_env, {
    ROLE         = "app"
    DB_USER      = trimsuffix(local.app_sa_email, ".gserviceaccount.com")
    IAP_AUDIENCE = "/projects/${data.google_project.app.number}/locations/${var.region}/services/${local.web_name}"
  })

  depends_on = [google_project_service.app]
}

# Where other Claude clients connect: an MCP endpoint and the sign-in for it.
# Public, because Claude's own servers call it, so there is no IAP here. What
# protects it: every call needs a token, and a token is only ever issued after
# a person signed in to the pages (behind IAP) approves the connection there.
# It serves none of the API's own routes. It reads and writes the same data as
# the API on a person's behalf, so it runs as the same identity.
module "agents" {
  count  = local.agents ? 1 : 0
  source = "./modules/cloud-run-service"

  name                  = local.agents_name
  service_account_email = google_service_account.runtime["app"].email
  project_id            = var.project_id
  project_number        = data.google_project.app.number
  region                = var.region
  image                 = var.image
  labels                = local.labels
  deletion_protection   = var.deletion_protection
  encryption_key        = local.keys.run

  invoker_members = ["allUsers"]

  vpc_direct_subnet = local.subnetwork
  max_instances     = 3

  env_vars = merge(local.common_env, {
    ROLE    = "agents"
    DB_USER = trimsuffix(local.app_sa_email, ".gserviceaccount.com")
  })

  depends_on = [google_project_service.app]
}

# The redirect behind measured short links. Public by nature: anyone who is
# given a link, or scans its QR code, follows it. It answers one thing, a
# link's address, by sending the visitor on and recording the visit; none of
# the API's routes are served. It reads links and writes clicks in the same
# database, so it runs as the same identity as the API.
module "links" {
  count  = local.links ? 1 : 0
  source = "./modules/cloud-run-service"

  name                  = local.links_name
  service_account_email = google_service_account.runtime["app"].email
  project_id            = var.project_id
  project_number        = data.google_project.app.number
  region                = var.region
  image                 = var.image
  labels                = local.labels
  deletion_protection   = var.deletion_protection
  encryption_key        = local.keys.run

  invoker_members = ["allUsers"]

  vpc_direct_subnet = local.subnetwork
  max_instances     = 3

  env_vars = merge(local.common_env, {
    ROLE    = "links"
    DB_USER = trimsuffix(local.app_sa_email, ".gserviceaccount.com")
  })

  depends_on = [google_project_service.app]
}

# Publishing and scheduled jobs. No public or IAP entry: internal ingress only,
# and only the invoker identity may call it. Cloud Scheduler and Cloud Tasks in
# the same project count as internal traffic.
module "worker" {
  source = "./modules/cloud-run-service"

  name                  = local.worker_name
  service_account_email = google_service_account.runtime["worker"].email
  project_id            = var.project_id
  project_number        = data.google_project.app.number
  region                = var.region
  image                 = var.image
  labels                = local.labels
  deletion_protection   = var.deletion_protection
  encryption_key        = local.keys.run

  ingress         = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  invoker_members = ["serviceAccount:${google_service_account.invoker.email}"]

  vpc_direct_subnet = local.subnetwork
  max_instances     = 3

  env_vars = merge(local.common_env, {
    ROLE    = "worker"
    DB_USER = trimsuffix(local.worker_sa_email, ".gserviceaccount.com")
  })

  depends_on = [google_project_service.app]
}

# --- Operator jobs --------------------------------------------------------------
# Run by hand: scripts/db-bootstrap.sh (once per install) and scripts/deploy.sh
# (each release, which runs the migration). Both run as the DBA identity, which owns the schema.

module "db_bootstrap" {
  source = "./modules/cloud-run-job"

  name                  = "${var.name}-db-bootstrap"
  project_id            = var.project_id
  region                = var.region
  service_account_email = module.database.dba_service_account
  image                 = var.image
  args                  = ["python", "-m", "aperture_social_api.ops", "bootstrap"]
  vpc_direct_subnet     = local.subnetwork
  labels                = local.labels
  deletion_protection   = var.deletion_protection
  encryption_key        = local.keys.run

  env_vars = merge(local.common_env, {
    ROLE             = "ops"
    DB_USER          = local.dba_user
    RUNTIME_DB_USERS = join(",", values(local.db_users))
    # Read when the job runs. Cloud Run will not create a job that mounts a
    # secret with no version, and this one is only filled for a few seconds.
    DB_BOOTSTRAP_SECRET = google_secret_manager_secret.db_bootstrap.id
  })

  depends_on = [google_secret_manager_secret_iam_member.db_bootstrap]
}

module "db_migrate" {
  source = "./modules/cloud-run-job"

  name                  = "${var.name}-db-migrate"
  project_id            = var.project_id
  region                = var.region
  service_account_email = module.database.dba_service_account
  image                 = var.image
  args                  = ["python", "-m", "aperture_social_api.ops", "migrate"]
  vpc_direct_subnet     = local.subnetwork
  labels                = local.labels
  deletion_protection   = var.deletion_protection
  encryption_key        = local.keys.run

  env_vars = merge(local.common_env, {
    ROLE    = "ops"
    DB_USER = local.dba_user
  })
}

# --- Scheduling ---------------------------------------------------------------
# Cloud Scheduler ticks the worker every minute; the tick claims due posts and
# enqueues one task per network. Tasks carry ids only, never post content.
# Without the queue (var.publish_queue = false) the tick publishes them itself.

resource "google_cloud_tasks_queue" "publish" {
  count    = var.publish_queue ? 1 : 0
  project  = var.project_id
  name     = "${var.name}-publish"
  location = var.region

  rate_limits {
    max_dispatches_per_second = 5
    max_concurrent_dispatches = 5
  }

  # One attempt: the worker never republishes on its own. A failed or
  # ambiguous publish is reconciled against the platform first.
  retry_config {
    max_attempts = 1
  }

  depends_on = [google_project_service.app]
}

resource "google_cloud_tasks_queue_iam_member" "enqueuer" {
  for_each = var.publish_queue ? local.runtime_sas : {}
  project  = var.project_id
  location = var.region
  name     = google_cloud_tasks_queue.publish[0].name
  role     = "roles/cloudtasks.enqueuer"
  member   = "serviceAccount:${each.value}"

  depends_on = [google_service_account.runtime]
}

# Enqueuing a task that carries the invoker's identity needs actAs on it.
resource "google_service_account_iam_member" "invoker_user" {
  for_each           = local.runtime_sas
  service_account_id = google_service_account.invoker.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${each.value}"

  depends_on = [google_service_account.runtime]
}

resource "google_cloud_scheduler_job" "tick" {
  project     = var.project_id
  region      = var.region
  name        = "${var.name}-tick"
  description = "Every minute: publish due posts and run due maintenance"
  schedule    = "* * * * *"
  time_zone   = "Etc/UTC"

  attempt_deadline = "60s"

  # No retry_config: the default is zero retries, and the next tick is a minute away.

  http_target {
    http_method = "POST"
    uri         = "${module.worker.service_uri}/internal/tick"

    oidc_token {
      service_account_email = google_service_account.invoker.email
      audience              = module.worker.service_uri
    }
  }

  depends_on = [google_project_service.app]
}

# --- Custom domain ------------------------------------------------------------
# Cloud Run domain mapping with a Google-managed certificate; no load balancer.
# The identity applying Terraform must be a verified owner of the domain in
# Google Search Console.

resource "google_cloud_run_domain_mapping" "app" {
  name     = var.domain
  location = var.region
  project  = var.project_id

  metadata {
    namespace = var.project_id
    labels    = local.labels
  }

  spec {
    route_name       = module.web.service_name
    certificate_mode = "AUTOMATIC"
  }

  lifecycle {
    ignore_changes = [spec[0].certificate_mode]
  }
}

resource "google_cloud_run_domain_mapping" "agents" {
  count    = local.agents ? 1 : 0
  name     = var.agents_domain
  location = var.region
  project  = var.project_id

  metadata {
    namespace = var.project_id
    labels    = local.labels
  }

  spec {
    route_name       = module.agents[0].service_name
    certificate_mode = "AUTOMATIC"
  }

  lifecycle {
    ignore_changes = [spec[0].certificate_mode]
  }
}

resource "google_cloud_run_domain_mapping" "links" {
  count    = local.links ? 1 : 0
  name     = var.links_domain
  location = var.region
  project  = var.project_id

  metadata {
    namespace = var.project_id
    labels    = local.labels
  }

  spec {
    route_name       = module.links[0].service_name
    certificate_mode = "AUTOMATIC"
  }

  lifecycle {
    ignore_changes = [spec[0].certificate_mode]
  }
}
