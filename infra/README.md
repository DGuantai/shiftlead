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


## Deploys (Step 10, 2026-12-13)

Who owns what:

- **Terraform** (`make tf-plan` / `make tf-apply`, by hand) owns the infrastructure: apps, job,
  probes, scaling, secrets, env vars, network.
- **CI** (`.github/workflows/deploy-dev.yml`) owns *which image runs*. After `publish images`
  succeeds on `main`, it deploys that commit: migrate job → api → worker → smoke test.
- `make tf-plan` reads the image tag that is live on the api and plans with it,
  so a Terraform run never rolls a deploy back. `image_tag` in `dev.tfvars` is only
  used for a fresh environment.

The GitHub identity `id-github-shiftlead` has the custom role **Shopfloor Deployer (dev)**
(`infra/bootstrap/shopfloor-deployer-role.json`) on `rg-shopfloor-dev`. It can update and run
the container apps and job, but can't delete them or touch Postgres, Key Vault, the network
or role assignments.

### Roll back (or forward)

Actions → **deploy-dev** → Run workflow → `image_tag` = the full SHA to run. Any commit whose
`publish images` job succeeded works. It runs the same path as a normal deploy.

Migrations are forward-only (ADR-0003). An older image simply doesn't know about newer
migrations, and the runner ignores rows it has no file for. So a rollback is only safe if the
newer schema still works with the older code. Write migrations expand-then-contract
(add first, remove in a later release) to keep it that way.