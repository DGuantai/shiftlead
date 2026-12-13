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


## GitHub Actions → Azure (OIDC, done once by hand, 2026-12-13)

Workflows log in to Azure with short-lived OIDC tokens. No password or client secret exists anywhere.

- User-assigned managed identity `id-github-shiftlead` in `rg-shiftlead-tfstate`
  (outside the Terraform state it will later deploy, so `terraform destroy` can't remove its own deployer).
- Federated credential `github-env-dev`: issuer `https://token.actions.githubusercontent.com`,
  audience `api://AzureADTokenExchange`, subject `repo:DGuantai@106957547/shiftlead@1488782562:environment:dev`
  (GitHub's immutable-ID subject format; this repo was created after 2026-07-15).
  Only jobs that run in the GitHub environment `dev` can use it.
- Roles: `Reader` on `rg-shopfloor-dev`. Step 10 adds what deploys need.
- GitHub environment `dev` (deployments from `main` only) holds the variables
  `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`. These are IDs, not secrets.
- Proof: `.github/workflows/azure-whoami.yml` (run by hand).
