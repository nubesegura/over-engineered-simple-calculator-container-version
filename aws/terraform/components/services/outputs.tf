output "service_names" {
  description = "Service name by service (alarm dimensions)."
  value       = { for name, service in module.service : name => service.service_name }
}
