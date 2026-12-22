output "kms_key_arn" {
  description = "ARN of the environment key."
  value       = module.kms.key_arn
}

output "alert_topic_arn" {
  description = "ARN of the alerts topic."
  value       = module.alerts.topic_arn
}

output "dead_letter_queue_arn" {
  description = "ARN of the dead-letter queue."
  value       = module.dead_letter.queue_arn
}
