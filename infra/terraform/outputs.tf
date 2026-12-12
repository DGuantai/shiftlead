output "resource_group_name" {
  value = azurerm_resource_group.main.name
}

output "container_app_environment_name" {
  value = azurerm_container_app_environment.main.name
}

output "container_app_environment_default_domain" {
  value = azurerm_container_app_environment.main.default_domain
}