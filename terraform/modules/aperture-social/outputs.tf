output "url" {
  description = "Where people open the app"
  value       = "https://${var.domain}"
}

output "dns_records" {
  description = "Records to create at the domain's DNS provider (not proxied)"
  value = concat(
    [for r in google_cloud_run_domain_mapping.app.status[0].resource_records : {
      name  = var.domain
      type  = r.type
      value = r.rrdata
    }],
    [for r in try(google_cloud_run_domain_mapping.agents[0].status[0].resource_records, []) : {
      name  = var.agents_domain
      type  = r.type
      value = r.rrdata
    }],
    [for r in try(google_cloud_run_domain_mapping.links[0].status[0].resource_records, []) : {
      name  = var.links_domain
      type  = r.type
      value = r.rrdata
    }],
  )
}

output "agents_url" {
  description = "The address to give Claude as a connector, or null when agents cannot connect"
  value       = local.agents ? "https://${var.agents_domain}/mcp" : null
}

output "redirect_uris" {
  description = "Callback URLs to register in each platform's developer app"
  value = {
    x    = "https://${var.domain}/connect/x/callback"
    meta = "https://${var.domain}/connect/meta/callback"
  }
}

output "links_url" {
  description = "Where measured short links live, or null when they are not offered"
  value       = local.links ? "https://${var.links_domain}" : null
}

output "secrets_awaiting_values" {
  description = "Secret Manager secrets an operator fills in by hand (gcloud secrets versions add <name> --data-file=-)"
  value       = sort([for s in google_secret_manager_secret.platform : s.secret_id])
}

output "service_accounts" {
  description = "Runtime identities"
  value = merge(local.runtime_sas, {
    web     = google_service_account.web.email
    invoker = google_service_account.invoker.email
    dba     = module.database.dba_service_account
  })
}

output "services" {
  description = "Cloud Run service names"
  value = {
    app    = module.web.service_name
    api    = module.api.service_name
    worker = module.worker.service_name
    agents = try(module.agents[0].service_name, null)
    links  = try(module.links[0].service_name, null)
  }
}

output "jobs" {
  description = "Operator jobs: run db_bootstrap once (scripts/db-bootstrap.sh), db_migrate each release"
  value = {
    db_bootstrap        = module.db_bootstrap.job_name
    db_migrate          = module.db_migrate.job_name
    db_bootstrap_secret = google_secret_manager_secret.db_bootstrap.secret_id
  }
}

output "database" {
  description = "Database location and the Postgres role name of each IAM user"
  value = {
    project         = local.db_project_id
    instance        = module.database.instance_name
    connection_name = module.database.connection_name
    name            = module.database.database
    iam_db_users    = module.database.iam_db_users
  }
}

output "media_bucket" {
  value = google_storage_bucket.media.name
}
