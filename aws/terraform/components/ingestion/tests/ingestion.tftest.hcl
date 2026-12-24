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
  app_secret_arn            = "arn:aws:secretsmanager:us-east-2:111122223333:secret:mock-app"
  db_host                   = "mock-db"
  db_port                   = 5432
  db_name                   = "calculator"
  repository_url            = "111122223333.dkr.ecr.us-east-2.amazonaws.com/ingest"
  repository_arn            = "arn:aws:ecr:us-east-2:111122223333:repository/ingest"
  ingest_bucket_name        = "mock-bucket"
  ingest_bucket_arn         = "arn:aws:s3:::mock-bucket"
  dead_letter_queue_arn     = "arn:aws:sqs:us-east-2:111122223333:mock-queue"
}

run "dynamodb" {
  command = plan

  variables {
    data_store     = "dynamodb"
    app_secret_arn = null
    db_host        = null
    db_port        = null
    db_name        = null
  }

  assert {
    condition = (
      local.environment.HISTORY_TABLE_NAME == "mock-history" && !contains(keys(local.environment), "APP_SECRET_ARN") &&
      length([for a in flatten(local.statements[*].actions) : a if startswith(a, "secretsmanager:")]) == 0 &&
      contains(flatten(local.statements[*].actions), "dynamodb:PutItem")
    )
    error_message = "dynamodb passes no secret setting or statement."
  }
}
