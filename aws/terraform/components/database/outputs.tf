output "address" {
  description = "DNS name of the database instance."
  value       = module.database.address
}

output "port" {
  description = "Port of the database instance."
  value       = module.database.port
}

output "db_name" {
  description = "Name of the initial database."
  value       = module.database.db_name
}

output "identifier" {
  description = "Identifier of the database instance."
  value       = module.database.identifier
}

output "master_secret_arn" {
  description = "ARN of the master secret created by RDS (never its value)."
  value       = module.database.master_secret_arn
}

output "master_secret_name" {
  description = "Name of the master secret without the random suffix."
  value       = module.database.master_secret_name
}

output "alarm_names" {
  description = "Alarm names by key."
  value       = module.alarms.alarm_names
}
