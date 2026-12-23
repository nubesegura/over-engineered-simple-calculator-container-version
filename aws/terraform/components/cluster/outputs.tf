output "cluster_arn" {
  description = "ARN of the cluster."
  value       = module.cluster.cluster_arn
}

output "cluster_name" {
  description = "Name of the cluster."
  value       = module.cluster.cluster_name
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
  value       = var.job_subnet_ids
}

output "migrate_security_group_id" {
  description = "Security group of the run-task call of the migration."
  value       = var.job_security_group_id
}
