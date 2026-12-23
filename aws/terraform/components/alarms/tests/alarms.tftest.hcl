mock_provider "aws" {}

variables {
  context         = "oecalc"
  region_code     = "useast2"
  env_type        = "dev"
  alert_topic_arn = "arn:aws:sns:us-east-2:111122223333:mock-topic"
  cluster_name    = "mock-cluster"
  service_names   = { add = "s-add", sub = "s-sub", mul = "s-mul", div = "s-div", history = "s-history" }
  target_group_arns = {
    add     = "arn:aws:elasticloadbalancing:us-east-2:111122223333:targetgroup/mock-add/1"
    sub     = "arn:aws:elasticloadbalancing:us-east-2:111122223333:targetgroup/mock-sub/2"
    mul     = "arn:aws:elasticloadbalancing:us-east-2:111122223333:targetgroup/mock-mul/3"
    div     = "arn:aws:elasticloadbalancing:us-east-2:111122223333:targetgroup/mock-div/4"
    history = "arn:aws:elasticloadbalancing:us-east-2:111122223333:targetgroup/mock-hist/5"
  }
  listener_arn           = "arn:aws:elasticloadbalancing:us-east-2:111122223333:listener/app/mock-alb/abc/def"
  db_instance_identifier = "mock-db"
  ingest_rule_arn        = "arn:aws:events:us-east-2:111122223333:rule/mock-ingest"
  service_cpu_percent    = 80
  service_memory_percent = 80
  alb_5xx_count          = 5
  target_5xx_count       = 5
  db_free_storage_bytes  = 2147483648
  db_connections         = 60
  db_cpu_percent         = 80
}

run "the_21_alarms_of_the_cloudformation_stack" {
  command = plan

  assert {
    condition     = length(output.alarm_names) == 21 && output.alarm_names["add-memory"] == "alrm-useast2-oecalc-ecs-add-memory-dev"
    error_message = "Expected the 21 alarms with the CloudFormation names."
  }

  assert {
    condition = (
      local.alarms["history-healthy-hosts"].metric.dimensions.TargetGroup == "targetgroup/mock-hist/5" &&
      local.alarms["history-healthy-hosts"].metric.dimensions.LoadBalancer == "app/mock-alb/abc" &&
      local.alarms["ingest-failed-invocations"].metric.dimensions.RuleName == "mock-ingest" &&
      local.alarms["db-free-storage"].description == "The database has less than 2147483648 bytes of free storage"
    )
    error_message = "Unexpected metric dimensions or description."
  }
}
