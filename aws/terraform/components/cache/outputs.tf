output "redis_endpoint_address" {
  description = "Primary Redis endpoint address (TLS)."
  value       = module.cache.primary_endpoint_address
}

output "redis_port" {
  description = "Primary Redis endpoint port."
  value       = module.cache.port
}
