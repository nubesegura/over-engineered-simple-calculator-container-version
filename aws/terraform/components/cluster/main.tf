# ECS cluster, the one-off migration task and the resource policy of the master secret managed by RDS (this unit
# knows both roles that may read it).
data "aws_partition" "current" {}

data "aws_region" "current" {}

data "aws_caller_identity" "current" {}

module "cluster" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/ecs-cluster?ref=v0.4.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs"

  container_insights = var.enable_container_insights ? "enabled" : "disabled"
}

module "migrate" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/ecs-task?ref=v0.4.0"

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
    APP_SECRET_ARN    = var.app_secret_arn
    DB_HOST           = var.db_host
    DB_NAME           = var.db_name
    DB_PORT           = tostring(var.db_port)
  }

  statements = [
    {
      sid       = "ReadMasterAndApplicationSecrets"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [var.master_secret_arn, var.app_secret_arn]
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
              var.rotation_role_arn,
              "arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:root",
            ]
          }
          Bool = { "aws:PrincipalIsAWSService" = "false" }
        }
      },
    ]
  })
}
