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
