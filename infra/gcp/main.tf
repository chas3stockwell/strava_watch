resource "google_project_service" "services" {
  for_each = toset([
    "run.googleapis.com",
    "compute.googleapis.com",
    "redis.googleapis.com",
    "artifactregistry.googleapis.com",
    "vpcaccess.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
  ])
  service            = each.key
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "images" {
  location      = "us-east1"
  repository_id = var.name_prefix
  format        = "DOCKER"
  description   = "strava_watch edge CPU images"
  depends_on    = [google_project_service.services]
}

resource "google_compute_network" "vpc" {
  name                    = "${var.name_prefix}-vpc"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.services]
}

resource "google_compute_subnetwork" "edge" {
  for_each      = local.regions
  name          = "${var.name_prefix}-${each.value}"
  ip_cidr_range = cidrsubnet("10.10.0.0/16", 4, index(values(local.regions), each.value))
  region        = each.value
  network       = google_compute_network.vpc.id
  private_ip_google_access = true
}

# Serverless VPC Access connectors (legacy path). Cloud Run uses Direct VPC
# egress below; connectors remain available for older revisions.
resource "google_vpc_access_connector" "edge" {
  for_each      = local.regions
  name          = "${var.name_prefix}-${substr(each.value, 0, 8)}"
  region        = each.value
  network       = google_compute_network.vpc.name
  ip_cidr_range = cidrsubnet("10.20.0.0/16", 8, index(values(local.regions), each.value))
  min_instances = 2
  max_instances = 3
  depends_on    = [google_project_service.services]
}

resource "google_redis_instance" "cache" {
  for_each           = local.regions
  name               = "${var.name_prefix}-${each.value}"
  tier               = "BASIC"
  memory_size_gb     = 1
  region             = each.value
  redis_version      = "REDIS_7_0"
  authorized_network = google_compute_network.vpc.id
  connect_mode       = "DIRECT_PEERING"
  display_name       = "strava_watch ${each.key} projection cache"
  depends_on         = [google_project_service.services]
}

resource "google_service_account" "run" {
  account_id   = "${var.name_prefix}-run"
  display_name = "strava_watch Cloud Run runtime"
}

resource "google_cloud_run_v2_service" "edge" {
  for_each = local.regions
  name     = "${var.name_prefix}-${each.value}"
  location = each.value
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"

  template {
    service_account = google_service_account.run.email
    timeout         = "10s"
    scaling {
      min_instance_count = 0
      max_instance_count = 20
    }
    vpc_access {
      egress = "PRIVATE_RANGES_ONLY"
      network_interfaces {
        network    = google_compute_network.vpc.name
        subnetwork = google_compute_subnetwork.edge[each.key].name
      }
    }
    containers {
      image = var.image
      ports {
        container_port = 8080
      }
      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle = true
      }
      env {
        name  = "STRAVA_WATCH_REGION"
        value = each.key
      }
      env {
        name  = "REDIS_URL"
        value = "redis://${google_redis_instance.cache[each.key].host}:${google_redis_instance.cache[each.key].port}/0"
      }
      env {
        name  = "CACHE_TTL_SECONDS"
        value = "10"
      }
      env {
        name  = "PACE_MODEL_PATH"
        value = "/app/models/pace_decay.onnx"
      }
      startup_probe {
        http_get {
          path = "/healthz"
        }
        initial_delay_seconds = 0
        period_seconds        = 1
        failure_threshold     = 10
      }
    }
  }

  depends_on = [google_project_service.services]
}

resource "google_cloud_run_v2_service_iam_member" "public" {
  for_each = google_cloud_run_v2_service.edge
  name     = each.value.name
  location = each.value.location
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_compute_region_network_endpoint_group" "edge" {
  for_each              = local.regions
  name                  = "${var.name_prefix}-neg-${each.value}"
  region                = each.value
  network_endpoint_type = "SERVERLESS"
  cloud_run {
    service = google_cloud_run_v2_service.edge[each.key].name
  }
}

resource "google_compute_backend_service" "global" {
  name                  = "${var.name_prefix}-backend"
  protocol              = "HTTP"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  timeout_sec           = 10

  dynamic "backend" {
    for_each = google_compute_region_network_endpoint_group.edge
    content {
      group = backend.value.id
    }
  }

  log_config {
    enable      = true
    sample_rate = 1.0
  }
}

resource "google_compute_url_map" "global" {
  name            = "${var.name_prefix}-url-map"
  default_service = google_compute_backend_service.global.id
}

resource "google_compute_target_http_proxy" "http" {
  name    = "${var.name_prefix}-http-proxy"
  url_map = google_compute_url_map.global.id
}

resource "google_compute_global_address" "lb" {
  name = "${var.name_prefix}-lb-ip"
}

resource "google_compute_global_forwarding_rule" "http" {
  name                  = "${var.name_prefix}-http"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  ip_address            = google_compute_global_address.lb.id
  port_range            = "80"
  target                = google_compute_target_http_proxy.http.id
}

resource "google_compute_managed_ssl_certificate" "lb" {
  count = var.lb_domain == "" ? 0 : 1
  name  = "${var.name_prefix}-cert"
  managed {
    domains = [var.lb_domain]
  }
}

resource "google_compute_target_https_proxy" "https" {
  count            = var.lb_domain == "" ? 0 : 1
  name             = "${var.name_prefix}-https-proxy"
  url_map          = google_compute_url_map.global.id
  ssl_certificates = [google_compute_managed_ssl_certificate.lb[0].id]
}

resource "google_compute_global_forwarding_rule" "https" {
  count                 = var.lb_domain == "" ? 0 : 1
  name                  = "${var.name_prefix}-https"
  load_balancing_scheme = "EXTERNAL_MANAGED"
  ip_address            = google_compute_global_address.lb.id
  port_range            = "443"
  target                = google_compute_target_https_proxy.https[0].id
}

# Workload Identity Federation for GitHub Actions (no JSON keys).
resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "${var.name_prefix}-github"
  display_name              = "GitHub Actions"
  depends_on                = [google_project_service.services]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  display_name                       = "GitHub OIDC"
  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }
  attribute_condition = "assertion.repository == '${var.github_repository}'"
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account" "deploy" {
  account_id   = "${var.name_prefix}-deploy"
  display_name = "GitHub Actions deployer"
}

resource "google_service_account_iam_member" "wif" {
  service_account_id = google_service_account.deploy.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repository}"
}

resource "google_project_iam_member" "deploy_roles" {
  for_each = toset([
    "roles/run.admin",
    "roles/artifactregistry.writer",
    "roles/iam.serviceAccountUser",
    "roles/compute.networkAdmin",
    "roles/redis.admin",
    "roles/vpcaccess.admin",
  ])
  project = var.project_id
  role    = each.key
  member  = "serviceAccount:${google_service_account.deploy.email}"
}
