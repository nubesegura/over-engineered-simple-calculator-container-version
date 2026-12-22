# Application secret, rotation function in the private subnets, its errors alarm and the failed-rotation rule.
# Terraform never manages a value of the secret: the deployment writes the first one (aws/scripts/secret_seed.py) only
# when the secret has no AWSCURRENT version, and rotation owns it afterwards.
data "aws_partition" "current" {}

data "aws_region" "current" {}

data "aws_caller_identity" "current" {}

module "secret" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/secretsmanager-secret?ref=v0.3.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-app"

  description             = "Credential of the limited application database user (alternating users, rotated by the rotation function)"
  kms_key_arn             = var.kms_key_arn
  recovery_window_in_days = var.secret_recovery_window_days

  # No rotation when it is configured: the database user exists only after the migration.
  rotation = var.rotation_enabled ? {
    lambda_arn          = terraform_data.rotation_function.output
    schedule_expression = var.rotation_schedule_expression
    duration            = var.rotation_window_duration
    rotate_immediately  = false
  } : null
}

module "function" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/lambda-function?ref=v0.3.0"

  context          = var.context
  region_code      = var.region_code
  env_type         = var.env_type
  service          = "ecs-db-rotation"
  role_name_suffix = "fnc"

  runtime      = "python3.14"
  architecture = "arm64"
  handler      = "handler.handler"
  memory_mb    = 256
  timeout_s    = 60
  artifact     = var.artifact
  create_alias = false
  tracing      = false # X-Ray is prod only and this path is dev only.

  log_retention_days        = var.log_retention_days
  permissions_boundary_name = var.permissions_boundary_name
  trust_source_account      = true
  vpc                       = { subnet_ids = var.subnet_ids, security_group_ids = [var.security_group_id] }

  statements = [
    {
      sid = "RotateApplicationSecret"
      actions = [
        "secretsmanager:DescribeSecret",
        "secretsmanager:GetSecretValue",
        "secretsmanager:PutSecretValue",
        "secretsmanager:UpdateSecretVersionStage",
      ]
      resources = [module.secret.secret_arn]
    },
    {
      sid       = "ReadMasterSecret"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [var.master_secret_arn]
    },
    {
      # GetRandomPassword has no resource-level permissions.
      sid       = "GenerateRandomPassword"
      actions   = ["secretsmanager:GetRandomPassword"]
      resources = ["*"]
    },
    {
      sid       = "UseEnvironmentKeyThroughSecretsManager"
      actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
      resources = [var.kms_key_arn]
      condition = { StringEquals = { "kms:ViaService" = ["secretsmanager.${data.aws_region.current.region}.amazonaws.com"] } }
    },
  ]

  environment = {
    MASTER_SECRET_ARN = var.master_secret_arn
    DB_SSL_CA_FILE    = "/var/task/rds-global-bundle.crt"
  }

  alarm_topic_arn = var.alert_topic_arn
  alarms = {
    errors = {
      period              = 300
      threshold           = 1
      comparison_operator = "GreaterThanOrEqualToThreshold"
      description         = "The database rotation function failed; the application credential may not have rotated"
    }
  }
}

# Only Secrets Manager, only for the application secret.
resource "aws_lambda_permission" "secrets_manager" {
  action         = "lambda:InvokeFunction"
  function_name  = module.function.function_name
  principal      = "secretsmanager.amazonaws.com"
  source_arn     = module.secret.secret_arn
  source_account = data.aws_caller_identity.current.account_id
}

# Hands the function ARN to the rotation only after the permission exists (a depends_on on the module is a cycle).
resource "terraform_data" "rotation_function" {
  input = module.function.function_arn

  depends_on = [aws_lambda_permission.secrets_manager]
}

# Rotation events carry the secret in detail.additionalEventData.SecretId (ARN or name): the prefixes match both forms
# for the application secret and the master secret.
locals {
  secret_arn_prefix = "arn:${data.aws_partition.current.partition}:secretsmanager:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:secret:"
}

module "rotation_failed" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/eventbridge-rule?ref=v0.3.0"

  context         = var.context
  region_code     = var.region_code
  env_type        = var.env_type
  name_descriptor = "ecs-db-rotation-failed"
  description     = "A Secrets Manager rotation of this environment failed"
  bus_name        = "default"

  event_pattern_json = jsonencode({
    source = ["aws.secretsmanager"]
    detail = {
      eventSource = ["secretsmanager.amazonaws.com"]
      eventName   = ["RotationFailed"]
      additionalEventData = {
        SecretId = [
          { prefix = "${local.secret_arn_prefix}${module.secret.secret_name}" },
          { prefix = module.secret.secret_name },
          { prefix = "${local.secret_arn_prefix}${var.master_secret_name}" },
          { prefix = var.master_secret_name },
        ]
      }
    }
  })

  target = {
    id          = "alerts-topic"
    arn         = var.alert_topic_arn
    max_age     = 3600
    max_retries = 3
    dlq_arn     = var.dead_letter_queue_arn
  }
}
