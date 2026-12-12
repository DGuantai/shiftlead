# infra

Terraform for Shopfloor on Azure (Container Apps). Code: `terraform/`.

## State bootstrap (done once by hand, 2026-12-12)

Terraform keeps its state in Azure Storage, which Terraform can't create for itself:

- Resource group `rg-shiftlead-tfstate` (North Europe), with a `CanNotDelete` lock.
- Storage account (name in `terraform/backend.hcl`): Standard_LRS, HTTPS only, TLS 1.2,
  public blob access off, **shared key access off** (Entra ID only), blob versioning
  and 30-day soft delete.
- Container `tfstate`. Access: `Storage Blob Data Contributor` on the account.

State contains secrets in plain text: never copy it locally into the repo, never commit it.

## Run

```bash
cd infra/terraform
export ARM_SUBSCRIPTION_ID=$(az account show --query id -o tsv)
terraform init -backend-config=backend.hcl
terraform plan -var-file=dev.tfvars -out=dev.tfplan
terraform apply dev.tfplan
```