output "service_names" {
  description = "Service name by service (alarm dimensions)."
  value       = { for name, service in module.service : name => service.service_name }
}

output "task_definition_arns" {
  description = "Task definition with its revision by service, checked by the deployment."
  value       = { for name, task in module.task : name => task.task_definition_arn }
}
