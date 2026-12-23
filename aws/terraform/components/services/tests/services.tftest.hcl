mock_provider "aws" {
  mock_data "aws_region" {
    defaults = { region = "us-east-2" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "111122223333" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws", dns_suffix = "amazonaws.com" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::111122223333:role/mock" }
  }
}

variables {
  context                   = "oecalc"
  region_code               = "useast2"
  env_type                  = "dev"
  permissions_boundary_name = "iamp-useast2-baseline-boundary-org"
  log_retention_days        = 14
  cpu                       = 256
  memory_mb                 = 512
  image_tag                 = "abc123"
  web_origin                = "https://example.test"
  cluster_arn               = "arn:aws:ecs:us-east-2:111122223333:cluster/mock"
  subnet_ids                = ["subnet-00000000000000000"]
  security_group_id         = "sg-00000000000000000"
  kms_key_arn               = "arn:aws:kms:us-east-2:111122223333:key/environment"
  alert_topic_arn           = "arn:aws:sns:us-east-2:111122223333:mock-topic"
  history_table_name        = "mock-history"
  history_table_arn         = "arn:aws:dynamodb:us-east-2:111122223333:table/mock-history"
  history_kms_key_arn       = "arn:aws:kms:us-east-2:111122223333:key/history"
  desired_count             = 1
  dead_letter_queue_arn     = "arn:aws:sqs:us-east-2:111122223333:mock-queue"
  stop_schedule             = "cron(50 21 * * ? *)"
  start_schedule            = "cron(15 8 * * ? *)"
  time_zone                 = "America/Panama"
  app_secret_arn            = "arn:aws:secretsmanager:us-east-2:111122223333:secret:mock-app"
  db_host                   = "mock-db"
  db_port                   = 5432
  db_name                   = "calculator"
  redis_host                = "mock-cache"
  redis_port                = 6379
  repository_urls           = { for s in ["add", "sub", "mul", "div", "history"] : s => "111122223333.dkr.ecr.us-east-2.amazonaws.com/${s}" }
  repository_arns           = { for s in ["add", "sub", "mul", "div", "history"] : s => "arn:aws:ecr:us-east-2:111122223333:repository/${s}" }
  target_group_arns         = { for s in ["add", "sub", "mul", "div", "history"] : s => "arn:aws:elasticloadbalancing:us-east-2:111122223333:targetgroup/${s}/0" }
}

run "postgres" {
  command = plan

  assert {
    condition = (
      !contains(keys(local.environment["add"]), "HISTORY_TABLE_NAME") && local.environment["add"].DB_HOST == "mock-db" &&
      alltrue([for s in local.statements : s[0].sid == "ReadApplicationSecret" && length(s) == 4])
    )
    error_message = "postgres keeps the secret, database and cache settings and no table."
  }
}

run "dynamodb" {
  command = plan

  variables {
    data_store     = "dynamodb"
    app_secret_arn = null
    db_host        = null
    db_port        = null
    db_name        = null
    redis_host     = null
    redis_port     = null
  }

  assert {
    condition = (
      length([for k in keys(local.environment["add"]) : k if startswith(k, "DB_") || startswith(k, "REDIS_") || k == "APP_SECRET_ARN"]) == 0 &&
      length([for a in flatten([for s in local.statements : s[*].actions]) : a if startswith(a, "secretsmanager:")]) == 0 &&
      join(",", local.statements["add"][0].actions) == "dynamodb:PutItem" && join(",", local.statements["history"][0].actions) == "dynamodb:Query"
    )
    error_message = "dynamodb passes no secret setting or statement and only the table action of each service."
  }
}

run "night_stop" {
  command = plan

  assert {
    condition = (
      length(aws_scheduler_schedule.night) == 10 &&
      jsondecode(aws_scheduler_schedule.night["add-stop"].target[0].input).DesiredCount == 0 &&
      jsondecode(aws_scheduler_schedule.night["add-start"].target[0].input).DesiredCount == 1
    )
    error_message = "Each service has a stop to 0 and a start to the desired count."
  }
}
