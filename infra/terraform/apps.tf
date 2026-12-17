# Step 8: the Shopfloor workloads. One migrate job and two container apps,
# all running the images CI published to GHCR for one commit (var.image_tag).
#
# Everything reads DATABASE_URL from Key Vault through the shared identity
# id-shopfloor-dev; nothing secret is written here or stored in state.

locals {
  image_prefix = "ghcr.io/dguantai/shiftlead"

  # Settings every Shopfloor process reads (see shopfloor/compose.yaml).
  common_env = {
    LOG_LEVEL       = "INFO"
    SERVICE_VERSION = var.image_tag
    ENVIRONMENT     = var.environment
  }

  # api and worker also need Redis and a connection pool. "redis" is the
  # container app from redis.tf: inside one environment, apps reach each
  # other by name. The pool is small because B1ms Postgres allows only ~50
  # connections in total: 3 api x 5 + 1 worker x 5 + migrate = 21.
  queue_env = merge(local.common_env, {
    REDIS_URL   = "redis://redis:6379/0"
    DB_POOL_MIN = "1"
    DB_POOL_MAX = "5"
  })
}

# ---------------------------------------------------------------- migrate --
# A job, not an app: it runs to completion and stops. Started by hand (or by
# the deploy workflow in Step 10) BEFORE a new api/worker version goes live.
resource "azurerm_container_app_job" "migrate" {
  name                         = "shopfloor-migrate"
  location                     = azurerm_resource_group.main.location
  resource_group_name          = azurerm_resource_group.main.name
  container_app_environment_id = azurerm_container_app_environment.main.id
  workload_profile_name        = "Consumption"
  replica_timeout_in_seconds   = 300
  replica_retry_limit          = 1
  tags                         = local.tags

  manual_trigger_config {
    parallelism              = 1
    replica_completion_count = 1
  }

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.apps.id]
  }

  secret {
    name                = "database-url"
    identity            = azurerm_user_assigned_identity.apps.id
    key_vault_secret_id = azurerm_key_vault_secret.database_url.versionless_id
  }

  template {
    container {
      name    = "migrate"
      image   = "${local.image_prefix}/shopfloor-api:${var.image_tag}"
      command = ["python", "-m", "shopfloor_common.migrate", "--dir", "/app/migrations"]
      cpu     = 0.25
      memory  = "0.5Gi"

      env {
        name        = "DATABASE_URL"
        secret_name = "database-url"
      }

      dynamic "env" {
        for_each = local.common_env
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }

  # The identity must be allowed to read the secret before Azure tries to.
  depends_on = [azurerm_role_assignment.kv_user_apps]
}

# -------------------------------------------------------------------- api --
resource "azurerm_container_app" "api" {
  name                         = "api"
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.apps.id]
  }

  secret {
    name                = "database-url"
    identity            = azurerm_user_assigned_identity.apps.id
    key_vault_secret_id = azurerm_key_vault_secret.database_url.versionless_id
  }

  template {
    # Scale to zero (Step 11b): no requests for a while, no replicas, no cost.
    # The first request after that waits for a cold start (~10-30 s).
    min_replicas = 0
    max_replicas = 3

    # Add a replica for every 50 requests in flight; also wakes the api from 0.
    http_scale_rule {
      name                = "http-concurrency"
      concurrent_requests = "50"
    }

    container {
      name   = "api"
      image  = "${local.image_prefix}/shopfloor-api:${var.image_tag}"
      cpu    = 0.5
      memory = "1Gi"

      env {
        name        = "DATABASE_URL"
        secret_name = "database-url"
      }

      dynamic "env" {
        for_each = merge(local.queue_env, { CACHE_MAX_ITEMS = "1000" })
        content {
          name  = env.key
          value = env.value
        }
      }

      # Liveness: "is the process alive?" No dependencies, so a Postgres
      # blip never gets the api restarted.
      liveness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/healthz"
      }

      # Readiness: "send it traffic?" Fails while Postgres or Redis is down,
      # which takes the replica out of rotation without killing it.
      readiness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/readyz"
      }
    }
  }

  ingress {
    external_enabled           = true
    target_port                = 8000
    transport                  = "auto"
    allow_insecure_connections = false

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  depends_on = [azurerm_role_assignment.kv_user_apps]
}

# ----------------------------------------------------------------- worker --
# No ingress: nothing calls the worker. It pulls orders from the Redis stream.
resource "azurerm_container_app" "worker" {
  name                         = "worker"
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.apps.id]
  }

  secret {
    name                = "database-url"
    identity            = azurerm_user_assigned_identity.apps.id
    key_vault_secret_id = azurerm_key_vault_secret.database_url.versionless_id
  }

  template {
    # Fixed at 1 replica (Step 11). We tried scaling on Redis queue lag, but
    # the autoscaler (KEDA) runs outside the Container Apps environment and
    # cannot reach our internal-only Redis container ("dial tcp ... i/o
    # timeout"). Queue-based autoscaling needs a queue KEDA can reach, such as
    # Azure Managed Redis or Service Bus. Never 0: with no working scaler,
    # nothing would ever wake a worker and orders would sit unprocessed.
    min_replicas = 1
    max_replicas = 1

    # Time to finish the order in hand after SIGTERM (compose: 15s).
    termination_grace_period_seconds = 15

    container {
      name   = "worker"
      image  = "${local.image_prefix}/shopfloor-worker:${var.image_tag}"
      cpu    = 0.25
      memory = "0.5Gi"

      env {
        name        = "DATABASE_URL"
        secret_name = "database-url"
      }

      dynamic "env" {
        for_each = local.queue_env
        content {
          name  = env.key
          value = env.value
        }
      }

      # Probes work on any port, ingress or not: 9100 is the worker's
      # metrics/health server.
      liveness_probe {
        transport = "HTTP"
        port      = 9100
        path      = "/healthz"
      }
    }
  }

  depends_on = [azurerm_role_assignment.kv_user_apps]
}