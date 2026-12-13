# Redis as a container app (plan default). Internal TCP only, exactly one
# replica, no disk: a restart loses whatever is queued. Fine for dev; see
# ADR-0002 and the stuck-pending-orders runbook.
resource "azurerm_container_app" "redis" {
  name                         = "redis"
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags

  template {
    # Never 0 (the queue would vanish) and never 2 (two separate Redises).
    min_replicas = 1
    max_replicas = 1

    container {
      name = "redis"
      # Docker's official image through AWS's public mirror: Docker Hub
      # rate-limits anonymous pulls, and Azure's outbound IPs are shared.
      image  = "public.ecr.aws/docker/library/redis:7.4-alpine"
      cpu    = 0.25
      memory = "0.5Gi"
      args = [
        "redis-server",
        "--appendonly", "no",
        "--maxmemory", "256mb",
        "--maxmemory-policy", "noeviction",
      ]

      liveness_probe {
        transport = "TCP"
        port      = 6379
      }
    }
  }

  ingress {
    external_enabled = false
    transport        = "tcp"
    target_port      = 6379
    exposed_port     = 6379

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }
}