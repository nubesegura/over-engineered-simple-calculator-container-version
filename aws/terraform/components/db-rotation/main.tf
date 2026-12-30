# Application secret, rotation function in the private subnets, its errors alarm, the failed-rotation rule, the one-off
# migration task and the resource policy of the master secret managed by RDS (this unit knows both roles that may read
# it). The rotation schedule is the db-rotation-schedule unit, applied after the migration creates the database user.
# Terraform never manages a value of the secret: the deployment writes the first one (aws/scripts/secret_seed.py) only
# when the secret has no AWSCURRENT version, and rotation owns it afterwards.
data "aws_partition" "current" {}

data "aws_region" "current" {}

data "aws_caller_identity" "current" {}

module "secret" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/secretsmanager-secret?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-app"

  description             = "Credential of the limited application database user (alternating users, rotated by the rotation function)"
  kms_key_arn             = var.kms_key_arn
  recovery_window_in_days = var.secret_recovery_window_days
}

module "function" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/lambda-function?ref=v1.0.0"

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
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/eventbridge-rule?ref=v1.0.0"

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

module "migrate" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/ecs-task?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-migrate"

  # The command is the image default. The task receives secret ARNs only, never a value.
  container_name   = "migrate"
  image            = "${var.image_repository_url}:${var.image_tag}"
  repository_arn   = var.image_repository_arn
  cpu              = var.task_cpu
  memory_mb        = var.task_memory_mb
  writable_volumes = { tmp = "/tmp" }

  environment = {
    ENVIRONMENT       = var.env_type
    MASTER_SECRET_ARN = var.master_secret_arn
    APP_SECRET_ARN    = module.secret.secret_arn
    DB_HOST           = var.db_host
    DB_NAME           = var.db_name
    DB_PORT           = tostring(var.db_port)
  }

  statements = [
    {
      sid       = "ReadMasterAndApplicationSecrets"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [var.master_secret_arn, module.secret.secret_arn]
    },
    {
      sid       = "DecryptSecretsWithEnvironmentKey"
      actions   = ["kms:Decrypt"]
      resources = [var.kms_key_arn]
      condition = { StringEquals = { "kms:ViaService" = ["secretsmanager.${data.aws_region.current.region}.amazonaws.com"] } }
    },
  ]

  log_retention_days        = var.log_retention_days
  permissions_boundary_name = var.permissions_boundary_name
}

# Only the migration task role, the rotation function role and the account root may read the master secret
# (RDS rotates it as a service). No block covers the policy of a secret that RDS creates.
resource "aws_secretsmanager_secret_policy" "master" {
  secret_arn          = var.master_secret_arn
  block_public_policy = true

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = { AWS = "*" }
        Action    = "secretsmanager:*"
        Resource  = "*"
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Sid       = "DenyReadExceptMigrationAndRotation"
        Effect    = "Deny"
        Principal = { AWS = "*" }
        Action    = "secretsmanager:GetSecretValue"
        Resource  = "*"
        Condition = {
          StringNotLike = {
            "aws:PrincipalArn" = [
              module.migrate.task_role_arn,
              module.function.role_arn,
              "arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:root",
            ]
          }
          Bool = { "aws:PrincipalIsAWSService" = "false" }
        }
      },
    ]
  })
}
