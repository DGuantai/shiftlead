data "azurerm_client_config" "current" {}

locals {
  # Key Vault and Postgres names are global across Azure. A short suffix
  # derived from the subscription ID makes them unique but never changes.
  suffix = substr(sha1(data.azurerm_client_config.current.subscription_id), 0, 6)
}

# One identity shared by api, worker and the migrate job. User-assigned, so it
# exists with its permissions before any app that uses it is created.
resource "azurerm_user_assigned_identity" "apps" {
  name                = "id-${local.name}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = local.tags
}

resource "azurerm_key_vault" "main" {
  name                       = "kv-${local.name}-${local.suffix}"
  location                   = azurerm_resource_group.main.location
  resource_group_name        = azurerm_resource_group.main.name
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  soft_delete_retention_days = 7
  purge_protection_enabled   = false
  tags                       = local.tags
}

# Whoever runs Terraform (you now, GitHub Actions later) may write secrets.
resource "azurerm_role_assignment" "kv_officer_runner" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.current.object_id
}

# The apps may only read them.
resource "azurerm_role_assignment" "kv_user_apps" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.apps.principal_id
  principal_type       = "ServicePrincipal"
}