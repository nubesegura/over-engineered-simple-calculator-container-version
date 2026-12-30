# The five HTTP services: for each one its task definition (with log group and roles) and its service behind a target
# group, plus the schedules that stop them at night and start them in the morning. Security group rules to the cache and the database belong to the cache and network units. Each data store has
# its own container settings and task role statements: nothing of the other one reaches the task.
data "aws_partition" "current" {}

data "aws_region" "current" {}

data "aws_caller_identity" "current" {}

locals {
  services = toset(["add", "sub", "mul", "div", "history"])
  # HTTPS port of the containers; it must match the security group rules and the target groups.
  container_port = 8443

  via_secrets = { StringEquals = { "kms:ViaService" = ["secretsmanager.${data.aws_region.current.region}.amazonaws.com"] } }
  via_sns     = { StringEquals = { "kms:ViaService" = ["sns.${data.aws_region.current.region}.amazonaws.com"] } }
  via_table   = { StringEquals = { "kms:ViaService" = ["dynamodb.${data.aws_region.current.region}.amazonaws.com"] } }

  postgres = var.data_store == "postgres"

  # References and addresses only: the secret value is read by the task at run time.
  environment = {
    for name in local.services : name => merge(
      {
        ENVIRONMENT         = var.env_type
        SERVICE_NAME        = name
        ALERT_TOPIC_ARN     = var.alert_topic_arn
        CORS_ALLOWED_ORIGIN = var.web_origin
        TLS_DIRECTORY       = "/dev/shm"
      },
      { for k, v in {
        APP_SECRET_ARN = var.app_secret_arn
        DB_HOST        = var.db_host
        DB_PORT        = var.db_port == null ? null : tostring(var.db_port)
        DB_NAME        = var.db_name
        REDIS_HOST     = var.redis_host
        REDIS_PORT     = var.redis_port == null ? null : tostring(var.redis_port)
        REDIS_TLS      = "true"
      } : k => v if local.postgres },
      # The account-based DynamoDB host is turned off: the gateway endpoint covers the regional one.
      { for k, v in {
        DATA_STORE                   = var.data_store
        HISTORY_TABLE_NAME           = var.history_table_name
        AWS_ACCOUNT_ID_ENDPOINT_MODE = "disabled"
      } : k => v if !local.postgres },
    )
  }

  # postgres: the application secret through the environment key, never the master secret.
  secret_statements = [
    {
      sid       = "ReadApplicationSecret"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [var.app_secret_arn]
      condition = {}
    },
    {
      sid       = "DecryptSecretWithEnvironmentKey"
      actions   = ["kms:Decrypt"]
      resources = [var.kms_key_arn]
      condition = local.via_secrets
    },
  ]

  # dynamodb: history only reads the table, the other services only write it.
  table_statements = {
    for s in local.services : s => [
      {
        sid       = s == "history" ? "ReadHistoryTable" : "WriteHistoryTable"
        actions   = [s == "history" ? "dynamodb:Query" : "dynamodb:PutItem"]
        resources = [var.history_table_arn]
        condition = {}
      },
      {
        sid       = "DecryptWithTableKey"
        actions   = ["kms:Decrypt"]
        resources = [var.history_kms_key_arn]
        condition = local.via_table
      },
    ]
  }

  alert_statements = [
    {
      sid       = "PublishAlerts"
      actions   = ["sns:Publish"]
      resources = [var.alert_topic_arn]
      condition = {}
    },
    {
      sid       = "UseEnvironmentKeyForAlerts"
      actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
      resources = [var.kms_key_arn]
      condition = local.via_sns
    },
  ]

  statements = {
    for s in local.services : s => concat(
      [for statement in local.secret_statements : statement if local.postgres],
      [for statement in local.table_statements[s] : statement if !local.postgres],
      local.alert_statements,
    )
  }
}

module "task" {
  source   = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/ecs-task?ref=v1.0.0"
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

  environment = local.environment[each.key]
  statements  = local.statements[each.key]

  log_retention_days        = var.log_retention_days
  permissions_boundary_name = var.permissions_boundary_name
}

# Circuit breaker with rollback and tags propagated to the tasks are fixed by the block. The apply does not wait for a
# stable deployment: a failed first creation would leave a tainted service. The deployment proves it in its own step.
module "service" {
  source   = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/ecs-service?ref=v1.0.0"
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
  wait_for_steady_state             = false
}

# Night stop: EventBridge Scheduler sets the desired count through the ECS API (universal target, no function). No block
# covers these schedules.
locals {
  schedules_name = "${var.region_code}-${var.context}-ecs-service-schedules-${var.env_type}"
  schedule_scope = "${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}"
  cluster_name   = element(split("/", var.cluster_arn), 1)

  night_schedules = merge([
    for s in local.services : {
      "${s}-stop"  = { service = s, expression = var.stop_schedule, count = 0, description = "Stop the ${s} service at night" }
      "${s}-start" = { service = s, expression = var.start_schedule, count = var.desired_count, description = "Start the ${s} service in the morning" }
    }
  ]...)

  # No iam:PassRole: a change of the desired count passes no role.
  schedule_statements = [
    {
      Sid      = "ChangeTheDesiredCountOfTheServices"
      Effect   = "Allow"
      Action   = "ecs:UpdateService"
      Resource = [for service in module.service : service.service_arn]
    },
    {
      Sid      = "SendFailedSchedulesToDeadLetterQueue"
      Effect   = "Allow"
      Action   = "sqs:SendMessage"
      Resource = var.dead_letter_queue_arn
    },
    {
      Sid       = "UseEnvironmentKeyForQueue"
      Effect    = "Allow"
      Action    = ["kms:GenerateDataKey", "kms:Decrypt"]
      Resource  = var.kms_key_arn
      Condition = { StringEquals = { "kms:ViaService" = "sqs.${data.aws_region.current.region}.${data.aws_partition.current.dns_suffix}" } }
    },
  ]
}

resource "aws_iam_role" "schedules" {
  name                 = "iamr-${local.schedules_name}"
  max_session_duration = 3600
  permissions_boundary = "arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:policy/${var.permissions_boundary_name}"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "scheduler.${data.aws_partition.current.dns_suffix}" }
      Action    = "sts:AssumeRole"
      Condition = { StringEquals = {
        "aws:SourceAccount" = data.aws_caller_identity.current.account_id
        "aws:SourceArn"     = "arn:${data.aws_partition.current.partition}:scheduler:${local.schedule_scope}:schedule-group/default"
      } }
    }]
  })
}

resource "aws_iam_role_policy" "schedules" {
  name = "iamp-${local.schedules_name}"
  role = aws_iam_role.schedules.id

  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = local.schedule_statements
  })
}

resource "aws_scheduler_schedule" "night" {
  for_each = local.night_schedules

  name                         = "evs-${var.region_code}-${var.context}-ecs-${each.key}-${var.env_type}"
  description                  = each.value.description
  schedule_expression          = each.value.expression
  schedule_expression_timezone = var.time_zone

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = "arn:${data.aws_partition.current.partition}:scheduler:::aws-sdk:ecs:updateService"
    role_arn = aws_iam_role.schedules.arn
    input = jsonencode({
      Cluster      = local.cluster_name
      Service      = module.service[each.value.service].service_name
      DesiredCount = each.value.count
    })

    retry_policy {
      maximum_retry_attempts       = 2
      maximum_event_age_in_seconds = 3600
    }

    dead_letter_config {
      arn = var.dead_letter_queue_arn
    }
  }

  # The service checks the role when the schedule is created.
  depends_on = [aws_iam_role_policy.schedules]
}
