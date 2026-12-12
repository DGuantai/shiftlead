locals {
  name = "shopfloor-${var.environment}"
  tags = {
    project     = "shiftlead"
    app         = "shopfloor"
    environment = var.environment
    managed_by  = "terraform"
  }
}

resource "azurerm_resource_group" "main" {
  name     = "rg-${local.name}"
  location = var.location
  tags     = local.tags
}

# Where logs from every container end up (queried with KQL).
resource "azurerm_log_analytics_workspace" "main" {
  name                = "log-${local.name}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  # Cost guard: stop ingesting after 0.5 GB in a day (resets daily).
  daily_quota_gb = 0.5
  tags           = local.tags
}

# The shared boundary all Shopfloor apps run in: one network, one log sink.
resource "azurerm_container_app_environment" "main" {
  name                       = "cae-${local.name}"
  location                   = azurerm_resource_group.main.location
  resource_group_name        = azurerm_resource_group.main.name
  logs_destination           = "log-analytics"
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id

  # A "workload profiles" environment using only the serverless Consumption
  # profile. This choice can't be added later without recreating the
  # environment, so we make it now.
  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }

  tags = local.tags
}