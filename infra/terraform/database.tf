# Generated fresh on every run and never written to state (ephemeral). It only
# reaches Azure when db_password_version changes: bump that to rotate.
ephemeral "random_password" "db" {
  length  = 32
  special = false # it goes inside a URL
}

resource "azurerm_postgresql_flexible_server" "main" {
  name                          = "psql-${local.name}-${local.suffix}"
  location                      = azurerm_resource_group.main.location
  resource_group_name           = azurerm_resource_group.main.name
  version                       = "16"
  sku_name                      = "B_Standard_B1ms"
  storage_mb                    = 32768
  storage_tier                  = "P4"
  backup_retention_days         = 7
  geo_redundant_backup_enabled  = false
  public_network_access_enabled = true

  administrator_login               = "shopfloor"
  administrator_password_wo         = ephemeral.random_password.db.result
  administrator_password_wo_version = var.db_password_version

  authentication {
    password_auth_enabled         = true
    active_directory_auth_enabled = false
  }

  tags = local.tags

  lifecycle {
    # Azure chooses the availability zone; don't try to move it back every plan.
    ignore_changes = [zone]
  }
}

resource "azurerm_postgresql_flexible_server_database" "shopfloor" {
  name      = "shopfloor"
  server_id = azurerm_postgresql_flexible_server.main.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}

# 0.0.0.0-0.0.0.0 is Azure's special rule for "any Azure service", which covers
# our Container Apps. Tradeoff of having no VNet: see Step 6.
resource "azurerm_postgresql_flexible_server_firewall_rule" "azure_services" {
  name             = "allow-azure-services"
  server_id        = azurerm_postgresql_flexible_server.main.id
  start_ip_address = "0.0.0.0"
  end_ip_address   = "0.0.0.0"
}

# The connection string exactly as Shopfloor expects it (ADR-0004: one opaque
# DATABASE_URL). Written once per password version, never stored in state.
resource "azurerm_key_vault_secret" "database_url" {
  name             = "database-url"
  key_vault_id     = azurerm_key_vault.main.id
  value_wo         = "postgresql://shopfloor:${ephemeral.random_password.db.result}@${azurerm_postgresql_flexible_server.main.fqdn}:5432/shopfloor?sslmode=require"
  value_wo_version = var.db_password_version

  depends_on = [azurerm_role_assignment.kv_officer_runner]
}