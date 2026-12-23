# The five HTTP services: for each one its task definition (with log group and roles) and its service behind a target
# group. Security group rules to the cache and the database belong to the cache and network units.
data "aws_region" "current" {}

locals {
  services = toset(["add", "sub", "mul", "div", "history"])
  # HTTPS port of the containers; it must match the security group rules and the target groups.
  container_port = 8443

  via_secrets = { StringEquals = { "kms:ViaService" = ["secretsmanager.${data.aws_region.current.region}.amazonaws.com"] } }
  via_sns     = { StringEquals = { "kms:ViaService" = ["sns.${data.aws_region.current.region}.amazonaws.com"] } }
}

module "task" {
  source   = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/ecs-task?ref=v0.4.0"
  for_each = local.services

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-${each.key}"

  container_name = each.key
  image          = "${var.repository_urls[each.key]}:${var.image_tag}"
  repository_arn = var.repository_arns[each.key]
  cpu            = var.cpu
  memory_mb      = var.memory_mb
  container_port = local.container_port

  # Scratch space (the TLS material is kept in /dev/shm).
  writable_volumes = { tmp = "/tmp" }

  # References and addresses only: the secret value is read by the task at run time.
  environment = {
    ENVIRONMENT         = var.env_type
    SERVICE_NAME        = each.key
    APP_SECRET_ARN      = var.app_secret_arn
    DB_HOST             = var.db_host
    DB_PORT             = tostring(var.db_port)
    DB_NAME             = var.db_name
    ALERT_TOPIC_ARN     = var.alert_topic_arn
    CORS_ALLOWED_ORIGIN = var.web_origin
    TLS_DIRECTORY       = "/dev/shm"
    REDIS_HOST          = var.redis_host
    REDIS_PORT          = tostring(var.redis_port)
    REDIS_TLS           = "true"
  }

  # The application secret and the alerts topic, through the environment key. No master secret.
  statements = [
    {
      sid       = "ReadApplicationSecret"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [var.app_secret_arn]
    },
    {
      sid       = "DecryptSecretWithEnvironmentKey"
      actions   = ["kms:Decrypt"]
      resources = [var.kms_key_arn]
      condition = local.via_secrets
    },
    {
      sid       = "PublishAlerts"
      actions   = ["sns:Publish"]
      resources = [var.alert_topic_arn]
    },
    {
      sid       = "UseEnvironmentKeyForAlerts"
      actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
      resources = [var.kms_key_arn]
      condition = local.via_sns
    },
  ]

  log_retention_days        = var.log_retention_days
  permissions_boundary_name = var.permissions_boundary_name
}

# Circuit breaker with rollback, wait for a stable deployment and tags propagated to the tasks are fixed by the block.
module "service" {
  source   = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/ecs-service?ref=v0.4.0"
  for_each = local.services

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-${each.key}"

  cluster_arn         = var.cluster_arn
  task_definition_arn = module.task[each.key].task_definition_arn
  desired_count       = var.desired_count
  subnet_ids          = var.subnet_ids
  security_group_ids  = [var.security_group_id]

  load_balancer = {
    target_group_arn = var.target_group_arns[each.key]
    container_name   = each.key
    container_port   = local.container_port
  }

  health_check_grace_period_seconds = 60
}
