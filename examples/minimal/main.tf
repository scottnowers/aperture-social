# The smallest install: one project, the module's own keys, no public services.
# Fill in the values marked "my-" and see docs/install.md for what must exist first.

terraform {
  required_version = ">= 1.7"
  required_providers {
    google      = { source = "hashicorp/google", version = ">= 6.34" }
    google-beta = { source = "hashicorp/google-beta", version = ">= 6.34" }
    time        = { source = "hashicorp/time", version = ">= 0.12" }
  }
}

module "aperture_social" {
  # Pin to a release tag's commit; never follow a branch.
  source = "git::https://github.com/scottnowers/aperture-social.git//terraform/modules/aperture-social?ref=v0.2.0"

  project_id = "my-app-project"
  region     = "us-central1"
  network    = "projects/my-host-project/global/networks/shared"
  subnetwork = "projects/my-host-project/regions/us-central1/subnetworks/apps"

  domain         = "social.example.org"
  access_members = ["group:social@example.org"]

  image     = "us-central1-docker.pkg.dev/my-build/containers/aperture-social-api:v0.2.0"
  web_image = "us-central1-docker.pkg.dev/my-build/containers/aperture-social-web:v0.2.0"

  # Networks that need developer apps (x, meta) can be added later.
  enabled_platforms = ["bluesky", "mastodon"]
}

output "aperture_social" {
  value = {
    url          = module.aperture_social.url
    dns_records  = module.aperture_social.dns_records
    database     = module.aperture_social.database
    services     = module.aperture_social.services
    jobs         = module.aperture_social.jobs
    media_bucket = module.aperture_social.media_bucket
  }
}
