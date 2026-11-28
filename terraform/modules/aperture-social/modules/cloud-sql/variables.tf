variable "name" {
  type        = string
  description = "Instance name: created when create_instance is true, otherwise looked up. Names can't be reused for about a week after deletion."
}

variable "create_instance" {
  type        = bool
  description = "Create a dedicated instance (true) or use an existing one (false)"
  default     = true
}

variable "project_id" {
  type        = string
  description = "Project that holds the instance (may differ from the app project)"
}

variable "region" {
  type    = string
  default = "us-central1"
}

variable "database_version" {
  type    = string
  default = "POSTGRES_17"
}

variable "tier" {
  type        = string
  description = "Machine tier. db-f1-micro is the cheapest (shared core, ~25 connections, no SLA)."
  default     = "db-f1-micro"
}

variable "availability_type" {
  type    = string
  default = "ZONAL"
}

variable "disk_size_gb" {
  type    = number
  default = 10
}

variable "private_network" {
  type        = string
  description = "Self link / id of the Shared VPC network (private services access already peered)"
}

variable "database" {
  type    = string
  default = "aperture_social"
}

variable "dba_account_id" {
  type    = string
  default = "sa-aperture-dba"
}

variable "dba_project_id" {
  type        = string
  description = "Project for the DBA service account (defaults to the instance's project). Put it in the app project so Cloud Run jobs there can run as it."
  default     = null
}

variable "dba_members" {
  type        = list(string)
  description = "Principals allowed to impersonate the DBA SA (migrations and admin)"
}

variable "runtime_service_accounts" {
  type        = list(string)
  description = "Service account emails that connect at runtime (data access only)"
  default     = []
}

variable "labels" {
  type    = map(string)
  default = {}
}

variable "deletion_protection" {
  type    = bool
  default = true
}

variable "encryption_key_name" {
  type        = string
  description = "CMEK for the instance's disks and backups. Changing it replaces the instance."
  default     = null
}
