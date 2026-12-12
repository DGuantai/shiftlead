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