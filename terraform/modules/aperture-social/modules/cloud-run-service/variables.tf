variable "name" {
  type        = string
  description = "Cloud Run service name (<app>-<region>)"
}

variable "service_account_email" {
  type        = string
  description = "Service account the service runs as"
}

variable "project_id" {
  type        = string
  description = "GCP project ID"
}

variable "region" {
  type        = string
  description = "GCP region"
  default     = "us-central1"
}

variable "image" {
  type        = string
  description = "Container image"
}

variable "env_vars" {
  type        = map(string)
  description = "Plain (non-secret) environment variables"
  default     = {}
}

variable "labels" {
  type        = map(string)
  description = "Labels applied to the service and its revisions"
  default     = {}
}

variable "ingress" {
  type        = string
  description = "INGRESS_TRAFFIC_ALL | INGRESS_TRAFFIC_INTERNAL_ONLY | INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  default     = "INGRESS_TRAFFIC_ALL"
}

variable "min_instances" {
  type    = number
  default = 0
}

variable "max_instances" {
  type    = number
  default = 2
}

variable "cpu" {
  type    = string
  default = "1"
}

variable "memory" {
  type    = string
  default = "512Mi"
}

variable "container_port" {
  type    = number
  default = 8080
}

variable "health_check_path" {
  type    = string
  default = "/health"
}

variable "deletion_protection" {
  type        = bool
  description = "Block terraform destroy of the service"
  default     = true
}

variable "iap_enabled" {
  type        = bool
  description = "Put Google IAP in front of the service (all ingress paths)"
  default     = false
}

variable "iap_members" {
  type        = list(string)
  description = "IAP access, e.g. domain:example.org, group:..., user:..."
  default     = []
}

variable "project_number" {
  type        = string
  description = "Project number (for the IAP service agent). Required when iap_enabled."
  default     = ""
}

variable "vpc_direct_subnet" {
  type        = string
  description = "Subnet self link for Direct VPC egress (null = no VPC access)"
  default     = null
}

variable "vpc_egress" {
  type        = string
  description = "PRIVATE_RANGES_ONLY (default) or ALL_TRAFFIC"
  default     = "PRIVATE_RANGES_ONLY"
}

variable "vpc_network_tags" {
  type    = list(string)
  default = []
}

variable "invoker_members" {
  type        = list(string)
  description = "Members granted roles/run.invoker on this service only "
  default     = []
}

variable "encryption_key" {
  type        = string
  description = "Customer-managed key for the service's container image and volumes, or null for Google-managed encryption"
  default     = null
}
