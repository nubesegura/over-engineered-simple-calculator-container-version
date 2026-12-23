output "app_secret_arn" {
  description = "ARN of the application secret (never its value)."
  value       = module.secret.secret_arn
}

output "app_secret_name" {
  description = "Name of the application secret."
  value       = module.secret.secret_name
}

output "function_name" {
  description = "Name of the rotation function."
  value       = module.function.function_name
}

output "function_role_arn" {
  description = "ARN of the rotation function role (allowed to read the master secret)."
  value       = module.function.role_arn
}

output "function_arn" {
  description = "ARN of the rotation function, known once Secrets Manager may invoke it (rotation schedule)."
  value       = terraform_data.rotation_function.output
}

output "migrate_task_definition_arn" {
  description = "Migration task definition with its revision, run by the deployment."
  value       = module.migrate.task_definition_arn
  # The run needs the secret policy in place.
  depends_on = [aws_secretsmanager_secret_policy.master]
}

output "migrate_log_group_name" {
  description = "Log group of the migration task."
  value       = module.migrate.log_group_name
}

output "migrate_subnet_ids" {
  description = "Subnets of the run-task call of the migration."
  value       = var.subnet_ids
}

output "migrate_security_group_id" {
  description = "Security group of the run-task call of the migration."
  value       = var.security_group_id
}
