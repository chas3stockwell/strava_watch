output "load_balancer_ip" {
  value       = google_compute_global_address.lb.address
  description = "Global external Application Load Balancer IPv4 address."
}

output "cloud_run_uris" {
  value = {
    for key, svc in google_cloud_run_v2_service.edge : key => svc.uri
  }
}

output "redis_hosts" {
  value = {
    for key, inst in google_redis_instance.cache : key => "${inst.host}:${inst.port}"
  }
}

output "artifact_registry" {
  value = google_artifact_registry_repository.images.name
}

output "workload_identity_provider" {
  value = google_iam_workload_identity_pool_provider.github.name
}

output "deploy_service_account" {
  value = google_service_account.deploy.email
}

output "region_map" {
  value = local.regions
}
