provider "azurerm" {
  features {}

  # Talk to storage with Entra identity, never account keys (they're disabled).
  storage_use_azuread = true

  # The subscription comes from ARM_SUBSCRIPTION_ID, so the ID stays out of
  # this public repo. Provider v5 no longer auto-registers resource
  # providers; we registered the ones we need by hand in Step 4.
}