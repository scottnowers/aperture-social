# An install for an organisation whose policies allow customer-managed keys
# only from a central key project and require them on Cloud Run and Cloud
# Tasks (what Cloud KMS Autokey sets up). Keys are asked for with key handles;
# Autokey creates each one and lets the right service agent use it.
#
# The database sits in a separate data project, and both optional public
# services are switched on. See docs/install.md.

terraform {
  required_version = ">= 1.7"
  required_providers {
    google      = { source = "hashicorp/google", version = ">= 6.34" }
    google-beta = { source = "hashicorp/google-beta", version = ">= 6.34" }
    time        = { source = "hashicorp/time", version = ">= 0.12" }
  }
}

locals {
  app_project  = "my-app-project"
  data_project = "my-data-project"
  region       = "us-west1"
}

# A key handle lives in the project of the resource it protects.
resource "google_kms_key_handle" "app" {
  for_each = {
    storage = "storage.googleapis.com/Bucket"
    secrets = "secretmanager.googleapis.com/Secret"
    run     = "run.googleapis.com/Service"
  }

  project                = local.app_project
  name                   = "social-${each.key}"
  location               = local.region
  resource_type_selector = each.value
}

resource "google_kms_key_handle" "database" {
  project                = local.data_project
  name                   = "social-database"
  location               = local.region
  resource_type_selector = "sqladmin.googleapis.com/Instance"
}

module "aperture_social" {
  source = "git::https://github.com/scottnowers/aperture-social.git//terraform/modules/aperture-social?ref=v0.2.0"

  name       = "social"
  project_id = local.app_project
  region     = local.region
  network    = "projects/my-host-project/global/networks/shared"
  subnetwork = "projects/my-host-project/regions/us-west1/subnetworks/apps"

  domain         = "social.example.org"
  agents_domain  = "agents.social.example.org"
  links_domain   = "go.example.org"
  access_members = ["group:social@example.org"]

  database = {
    project_id = local.data_project
  }

  kms = {
    create   = false
    database = google_kms_key_handle.database.kms_key
    storage  = google_kms_key_handle.app["storage"].kms_key
    secrets  = google_kms_key_handle.app["secrets"].kms_key
    run      = google_kms_key_handle.app["run"].kms_key
  }

  # Cloud Tasks would need its own customer-managed key, set per location
  # outside Terraform. Without the queue the worker publishes directly.
  publish_queue = false

  image     = "us-west1-docker.pkg.dev/my-build/containers/aperture-social-api:v0.2.0"
  web_image = "us-west1-docker.pkg.dev/my-build/containers/aperture-social-web:v0.2.0"
}

output "aperture_social" {
  value = {
    url         = module.aperture_social.url
    agents_url  = module.aperture_social.agents_url
    links_url   = module.aperture_social.links_url
    dns_records = module.aperture_social.dns_records
    database    = module.aperture_social.database
    services    = module.aperture_social.services
    jobs        = module.aperture_social.jobs
  }
}
