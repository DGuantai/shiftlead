output "resource_group_name" {
  value = azurerm_resource_group.main.name
}

output "container_app_environment_name" {
  value = azurerm_container_app_environment.main.name
}

output "container_app_environment_default_domain" {
  value = azurerm_container_app_environment.main.default_domain
}

output "postgres_fqdn" {
  value = azurerm_postgresql_flexible_server.main.fqdn
}

output "key_vault_name" {
  value = azurerm_key_vault.main.name
}

output "database_url_secret_id" {
  description = "Version-less Key Vault ID; apps always read the latest version."
  value       = azurerm_key_vault_secret.database_url.versionless_id
}

output "apps_identity_id" {
  value = azurerm_user_assigned_identity.apps.id
}

output "api_url" {
  value = "https://${azurerm_container_app.api.ingress[0].fqdn}"
}

output "migrate_job_name" {
  value = azurerm_container_app_job.migrate.name
}