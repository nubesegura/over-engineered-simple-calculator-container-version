output "ingest_rule_arn" {
  description = "ARN of the ingest rule (its name is the dimension of the failed-invocations alarm)."
  value       = module.ingest_rule.rule_arn
}
