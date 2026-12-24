output "ingest_rule_arn" {
  description = "ARN of the ingest rule (its name is the dimension of the failed-invocations alarm)."
  value       = module.ingest_rule.rule_arn
}

output "task_definition_arn" {
  description = "Ingest task definition with its revision, checked by the deployment."
  value       = module.task.task_definition_arn
}
