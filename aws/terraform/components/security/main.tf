# Customer managed key of the environment, alerts topic and the shared dead-letter queue with its alarm.
module "kms" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/kms-key?ref=v1.0.0"

  context          = var.context
  region_code      = var.region_code
  env_type         = var.env_type
  alias_descriptor = "ecs-data"
  name_tag         = true
  policy_id        = "kms-${var.region_code}-${var.context}-ecs-data-${var.env_type}"
  description      = "Main CMK of ${var.context} ecs backend (${var.env_type})"

  deletion_window_days       = var.kms_deletion_window_days
  restrict_to_caller_account = true
  via_services               = ["rds", "secretsmanager", "s3", "ecr", "sns", "sqs"]
  grant_via_services         = ["rds", "secretsmanager", "ecr"]
  service_producers          = ["cloudwatch.amazonaws.com", "events.amazonaws.com", "scheduler.amazonaws.com"]

  # EventBridge cannot publish to an encrypted topic when its key statement has a source condition.
  allow_events_without_source_account = var.kms_allow_events_without_source_account
}

module "alerts" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/sns-topic?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-alerts"
  kms_key_id  = module.kms.key_arn
  policy_id   = "AlertsTopicPolicy"

  allow_account_alarms = true
  allow_account_rules  = true
  email_endpoint       = var.alert_email == "" ? null : var.alert_email
}

module "dead_letter" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/sqs-queue?ref=v1.0.0"

  context           = var.context
  region_code       = var.region_code
  env_type          = var.env_type
  descriptor        = "ecs-dlq"
  kms_key_id        = module.kms.key_arn
  retention_seconds = 1209600
  policy_id         = "DeadLetterQueuePolicy"

  allow_account_rules     = true
  allow_account_schedules = true

  alarm = {
    topic_arn           = module.alerts.topic_arn
    description         = "A message reached the dead-letter queue (a rule target or a schedule failed)"
    comparison_operator = "GreaterThanOrEqualToThreshold"
    threshold           = 1
  }
}
