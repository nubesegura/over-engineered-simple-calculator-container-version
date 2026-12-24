output "table_name" {
  description = "Name of the history table."
  value       = module.table.table_name
}

output "table_arn" {
  description = "ARN of the history table."
  value       = module.table.table_arn
}

output "kms_key_arn" {
  description = "ARN of the key of the history table."
  value       = module.kms.key_arn
}
