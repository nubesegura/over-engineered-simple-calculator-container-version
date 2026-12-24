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
}

variables {
  context               = "oecalc"
  region_code           = "useast2"
  env_type              = "dev"
  subnet_ids            = ["subnet-00000000000000000", "subnet-11111111111111111"]
  security_group_id     = "sg-00000000000000000"
  kms_key_arn           = "arn:aws:kms:us-east-2:111122223333:key/environment"
  instance_class        = "db.t4g.micro"
  multi_az              = false
  backup_retention_days = 1
  export_engine_logs    = false
  log_retention_days    = 14
  alert_topic_arn       = "arn:aws:sns:us-east-2:111122223333:mock-topic"
  db_free_storage_bytes = 2147483648
  db_connections        = 60
  db_cpu_percent        = 80
}

run "the_3_database_alarms" {
  command = plan

  assert {
    condition     = length(output.alarm_names) == 3 && output.alarm_names["db-cpu"] == "alrm-useast2-oecalc-ecs-db-cpu-dev"
    error_message = "Expected the 3 database alarms with the CloudFormation names."
  }
}
