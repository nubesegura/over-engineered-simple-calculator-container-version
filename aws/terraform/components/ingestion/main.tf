# CSV ingestion: the ingest task definition (with log group and roles), the rule that starts one task per uploaded file,
# its role, and the rule that alerts when any task of the cluster fails. Each data store has its own
# container settings and task role statements: nothing of the other one reaches the task.
data "aws_partition" "current" {}

data "aws_region" "current" {}

data "aws_caller_identity" "current" {}

locals {
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region
  account_id = data.aws_caller_identity.current.account_id

  name_segments    = "${var.region_code}-${var.context}-ecs-ingest"
  ingest_rule_name = "evr-${local.name_segments}-${var.env_type}"
  ingest_family    = "ecst-${local.name_segments}-${var.env_type}"
  cluster_name     = element(split("/", var.cluster_arn), 1)
  arn_scope        = "${local.region}:${local.account_id}"

  via_secrets = { StringEquals = { "kms:ViaService" = ["secretsmanager.${local.region}.amazonaws.com"] } }
  via_s3      = { StringEquals = { "kms:ViaService" = ["s3.${local.region}.amazonaws.com"] } }
  via_sns     = { StringEquals = { "kms:ViaService" = ["sns.${local.region}.amazonaws.com"] } }
  via_table   = { StringEquals = { "kms:ViaService" = ["dynamodb.${local.region}.amazonaws.com"] } }

  postgres = var.data_store == "postgres"

  # INGEST_BUCKET and INGEST_KEY are not set here: the rule target injects them on every run.
  environment = merge(
    {
      ENVIRONMENT         = var.env_type
      SERVICE_NAME        = "ingest"
      ALERT_TOPIC_ARN     = var.alert_topic_arn
      CORS_ALLOWED_ORIGIN = var.web_origin
    },
    { for k, v in {
      APP_SECRET_ARN = var.app_secret_arn
      DB_HOST        = var.db_host
      DB_PORT        = var.db_port == null ? null : tostring(var.db_port)
      DB_NAME        = var.db_name
    } : k => v if local.postgres },
    # The account-based DynamoDB host is turned off: the gateway endpoint covers the regional one.
    { for k, v in {
      DATA_STORE                   = var.data_store
      HISTORY_TABLE_NAME           = var.history_table_name
      AWS_ACCOUNT_ID_ENDPOINT_MODE = "disabled"
    } : k => v if !local.postgres },
  )

  # The store (the application secret or the history table), the bucket prefixes, the keys and the alerts topic.
  # No ListBucket.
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

  table_statements = [
    {
      sid       = "WriteHistoryTable"
      actions   = ["dynamodb:PutItem"]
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

  common_statements = [
    {
      sid       = "ReadAndRemoveIncoming"
      actions   = ["s3:GetObject", "s3:DeleteObject"]
      resources = ["${var.ingest_bucket_arn}/incoming/*"]
      condition = {}
    },
    {
      sid     = "WriteResults"
      actions = ["s3:PutObject"]
      resources = [
        "${var.ingest_bucket_arn}/reports/*",
        "${var.ingest_bucket_arn}/processed/*",
        "${var.ingest_bucket_arn}/rejected/*",
      ]
      condition = {}
    },
    {
      sid       = "UseEnvironmentKeyForObjects"
      actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
      resources = [var.kms_key_arn]
      condition = local.via_s3
    },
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

  statements = concat(
    [for statement in local.secret_statements : statement if local.postgres],
    [for statement in local.table_statements : statement if !local.postgres],
    local.common_statements,
  )
}

module "task" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/ecs-task?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-ingest"

  container_name = "ingest"
  image          = "${var.repository_url}:${var.image_tag}"
  repository_arn = var.repository_arn
  cpu            = var.cpu
  memory_mb      = var.memory_mb

  writable_volumes = { tmp = "/tmp" }

  environment = local.environment
  statements  = local.statements

  log_retention_days        = var.log_retention_days
  permissions_boundary_name = var.permissions_boundary_name
}

# Rule role: starts the task, passes its two roles, tags the task it starts and sends undeliverable events to the
# dead-letter queue. No block covers it.
resource "aws_iam_role" "events" {
  name                 = "iamr-${local.name_segments}-events-${var.env_type}"
  max_session_duration = 3600
  permissions_boundary = "arn:${local.partition}:iam::${local.account_id}:policy/${var.permissions_boundary_name}"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "events.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = local.account_id }
        ArnEquals    = { "aws:SourceArn" = "arn:${local.partition}:events:${local.arn_scope}:rule/${local.ingest_rule_name}" }
      }
    }]
  })
}

resource "aws_iam_role_policy" "events" {
  name = "iamp-${local.name_segments}-events-${var.env_type}"
  role = aws_iam_role.events.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "RunIngestTask"
        Effect    = "Allow"
        Action    = "ecs:RunTask"
        Resource  = "arn:${local.partition}:ecs:${local.arn_scope}:task-definition/${local.ingest_family}:*"
        Condition = { ArnEquals = { "ecs:cluster" = var.cluster_arn } }
      },
      {
        Sid       = "PassIngestRoles"
        Effect    = "Allow"
        Action    = "iam:PassRole"
        Resource  = [module.task.task_role_arn, module.task.execution_role_arn]
        Condition = { StringEquals = { "iam:PassedToService" = "ecs-tasks.amazonaws.com" } }
      },
      {
        Sid       = "TagStartedTask"
        Effect    = "Allow"
        Action    = "ecs:TagResource"
        Resource  = "arn:${local.partition}:ecs:${local.arn_scope}:task/${local.cluster_name}/*"
        Condition = { StringEquals = { "ecs:CreateAction" = "RunTask" } }
      },
      {
        Sid      = "SendUndeliverableEvents"
        Effect   = "Allow"
        Action   = "sqs:SendMessage"
        Resource = var.dead_letter_queue_arn
      },
    ]
  })
}

# A CSV created under incoming/ starts one task run (3 attempts within 1 hour, then the dead-letter queue).
module "ingest_rule" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/eventbridge-rule?ref=v1.0.0"

  context         = var.context
  region_code     = var.region_code
  env_type        = var.env_type
  name_descriptor = "ecs-ingest"
  description     = "Starts the ingestion task when a CSV file arrives under incoming/"
  bus_name        = "default"

  event_pattern_json = jsonencode({
    source      = ["aws.s3"]
    detail-type = ["Object Created"]
    detail = {
      bucket = { name = [var.ingest_bucket_name] }
      object = { key = [{ wildcard = "incoming/*.csv" }] }
    }
  })

  target = {
    id          = "ingest-task"
    arn         = var.cluster_arn
    max_age     = 3600
    max_retries = 3
    dlq_arn     = var.dead_letter_queue_arn
  }
  target_role_arn = aws_iam_role.events.arn

  ecs_target = {
    task_definition_arn     = module.task.task_definition_arn
    subnet_ids              = var.subnet_ids
    security_group_ids      = [var.security_group_id]
    propagate_tags          = "TASK_DEFINITION"
    enable_ecs_managed_tags = true
  }

  input_transformer = {
    input_paths    = { bucket = "$.detail.bucket.name", key = "$.detail.object.key" }
    input_template = "{\"containerOverrides\":[{\"name\":\"ingest\",\"environment\":[{\"name\":\"INGEST_BUCKET\",\"value\":<bucket>},{\"name\":\"INGEST_KEY\",\"value\":<key>}]}]}"
  }

  # The rule must not fire before its role can start the task.
  depends_on = [aws_iam_role_policy.events]
}

# A task of this cluster alerts when its container exits by itself with a non-zero code or when it never starts. Tasks
# that the scheduler stops (night stop, deployments) do not: failed health checks reach the healthy host alarms.
module "task_failed_rule" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/eventbridge-rule?ref=v1.0.0"

  context         = var.context
  region_code     = var.region_code
  env_type        = var.env_type
  name_descriptor = "ecs-task-failed"
  description     = "Alerts when a task of the cluster stops with a non-zero exit code or fails to start"
  bus_name        = "default"

  event_pattern_json = jsonencode({
    source      = ["aws.ecs"]
    detail-type = ["ECS Task State Change"]
    detail = {
      clusterArn = [var.cluster_arn]
      lastStatus = ["STOPPED"]
      "$or" = [
        { containers = { exitCode = [{ "anything-but" = 0 }] }, stopCode = ["EssentialContainerExited"] },
        { stopCode = ["TaskFailedToStart"] },
      ]
    }
  })

  target = {
    id          = "alerts-topic"
    arn         = var.alert_topic_arn
    max_age     = 3600
    max_retries = 3
    dlq_arn     = var.dead_letter_queue_arn
  }

  input_transformer = {
    input_paths = {
      task   = "$.detail.taskArn"
      group  = "$.detail.group"
      reason = "$.detail.stoppedReason"
      time   = "$.time"
    }
    input_template = "\"An ECS task failed (non-zero exit code or it never started). Group: <group>. Task: <task>. Reason: <reason>. Time: <time>. See the task logs in CloudWatch.\""
  }
}
