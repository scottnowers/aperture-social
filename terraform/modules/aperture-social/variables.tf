# --- Where the app runs -------------------------------------------------------

variable "project_id" {
  type        = string
  description = "Existing project that runs the app (Cloud Run, keys, secrets, media bucket)"
}

variable "region" {
  type        = string
  description = "Region for every regional resource"
  default     = "us-central1"
}

variable "name" {
  type        = string
  description = "Prefix for resource names, so several installs can share a project"
  default     = "aperture-social"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,17}$", var.name))
    error_message = "name must be 3-18 characters: lowercase letters, digits and hyphens, starting with a letter."
  }
}

variable "labels" {
  type        = map(string)
  description = "Extra labels for every resource"
  default     = {}
}

# --- Network ------------------------------------------------------------------

variable "network" {
  type        = string
  description = "Self link or id of the VPC (usually a Shared VPC) the app and database use. Private services access must already be peered on it."
}

variable "subnetwork" {
  type        = string
  description = "Self link or id of the subnet, in var.region, used for Direct VPC egress"
}

# --- Access -------------------------------------------------------------------

variable "domain" {
  type        = string
  description = "Hostname the app is served on, e.g. social.example.org. The identity applying Terraform must be a verified owner of the domain in Google Search Console."
}

variable "agents_domain" {
  type        = string
  default     = null
  description = "Hostname other Claude clients connect to, e.g. agents.social.example.org. Setting it creates a public service on that name: an MCP endpoint whose sign-in can only be approved by someone signed in to the app. Null: agents cannot connect. Needs the same domain ownership as `domain`."
}

variable "links_domain" {
  type        = string
  default     = null
  description = "Hostname measured short links live on, e.g. go.example.org. Setting it creates a public service on that name that only redirects a link to its destination and counts the visit. Null: links are not offered. Keep it short: it is printed and scanned. Needs the same domain ownership as `domain`."
}

variable "access_members" {
  type        = list(string)
  description = "Who may sign in through IAP, e.g. [\"group:social@example.org\"] or [\"domain:example.org\"]"

  validation {
    condition     = length(var.access_members) > 0
    error_message = "Give at least one member, or nobody can sign in."
  }
}

# --- Database -----------------------------------------------------------------

variable "database" {
  type = object({
    create        = optional(bool, true)
    project_id    = optional(string) # defaults to var.project_id
    instance_name = optional(string) # required when create = false
    name          = optional(string, "aperture_social")
    tier          = optional(string, "db-f1-micro")
    dba_members   = optional(list(string), [])
  })
  description = <<-EOT
    The Postgres database. create = true makes a dedicated Cloud SQL instance;
    create = false adds a database and IAM users to an existing instance. Either
    way the instance may live in a different project on the same VPC, has a
    private IP only, and is reached with IAM authentication (no passwords).
    dba_members may impersonate the DBA service account to run migrations.
  EOT
  default     = {}

  validation {
    condition     = var.database.create || var.database.instance_name != null
    error_message = "database.instance_name is required when database.create is false."
  }
}

# --- Encryption keys -----------------------------------------------------------

variable "kms" {
  type = object({
    create   = optional(bool, true)
    database = optional(string)
    storage  = optional(string)
    secrets  = optional(string)
    run      = optional(string)
  })
  description = <<-EOT
    Customer-managed keys. By default the module creates a `data` key in the app
    project for the database, the media bucket and the secrets, and grants
    Google's service agents the use of it.

    Set create = false where an organisation policy allows keys only from a
    central key project (gcp.restrictCmekCryptoKeyProjects, as Cloud KMS Autokey
    sets up): give the full id of a key for each of database, storage and
    secrets. The module then creates no data key and grants nothing on yours;
    whoever made them (Autokey does this itself) must let each service's agent
    encrypt and decrypt.

    run, in either mode, is a key for the Cloud Run services and jobs. Null
    leaves them on Google-managed encryption; set it where a policy requires
    customer-managed keys for Cloud Run (gcp.restrictNonCmekServices).

    The `tokens` key is always the module's own, in the app project: the app
    uses it directly to wrap connected-account tokens, so it is not a key a
    Google service encrypts with and those policies do not apply to it.
  EOT
  default     = {}

  validation {
    condition = var.kms.create || (
      var.kms.database != null && var.kms.storage != null && var.kms.secrets != null
    )
    error_message = "With kms.create = false, give kms.database, kms.storage and kms.secrets."
  }
}

# --- Publishing ----------------------------------------------------------------

variable "publish_queue" {
  type        = bool
  description = "Send each post through a Cloud Tasks queue. False creates no queue: the worker and API publish in-process instead, one account after another. Use false where a policy requires customer-managed keys for Cloud Tasks (gcp.restrictNonCmekServices), which this module does not set up; it suits a small team."
  default     = true
}

# --- What the platforms see ----------------------------------------------------

variable "platform_app_name" {
  type        = string
  description = "Name shown by networks where the app registers itself (for example the 'posted via' label on Mastodon). Keep it plain."
  default     = "Social Publisher"
}

# --- Release ------------------------------------------------------------------

variable "image" {
  type        = string
  description = "Container image for the API and worker (apps/api: one image, two entrypoints)"
}

variable "web_image" {
  type        = string
  description = "Container image for the pages (apps/web)"
}

variable "enabled_platforms" {
  type        = set(string)
  description = "Networks to enable. X and Meta (Instagram, Facebook) each need developer app credentials added to Secret Manager; Bluesky and Mastodon need none."
  default     = ["bluesky", "mastodon", "x", "meta"]

  validation {
    condition     = length(setsubtract(var.enabled_platforms, ["bluesky", "mastodon", "x", "meta"])) == 0
    error_message = "enabled_platforms may contain only: bluesky, mastodon, x, meta."
  }
}

variable "deletion_protection" {
  type        = bool
  description = "Protect the database instance and services from terraform destroy"
  default     = true
}
