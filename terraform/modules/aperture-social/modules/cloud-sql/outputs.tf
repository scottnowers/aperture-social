output "instance_name" {
  value = local.instance.name
}

output "connection_name" {
  value = local.instance.connection_name
}

output "private_ip" {
  value = local.instance.private_ip_address
}

output "database" {
  value = google_sql_database.this.name
}

output "dba_service_account" {
  # From the resource, not the precomputed string, so anything that uses the
  # DBA identity waits for it to exist.
  value = google_service_account.dba.email
}

output "iam_db_users" {
  description = "Postgres role names of the IAM users (email minus .gserviceaccount.com)"
  value       = { for email, user in google_sql_user.iam : email => user.name }
}
