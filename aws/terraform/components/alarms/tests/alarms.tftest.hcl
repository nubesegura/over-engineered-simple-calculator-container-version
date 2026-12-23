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
  history_table_name     = "mock-history"
  ingest_rule_arn        = "arn:aws:events:us-east-2:111122223333:rule/mock-ingest"
  service_cpu_percent    = 80
  service_memory_percent = 80
  mute_schedule          = "cron(45 21 * * *)"
  mute_duration          = "PT11H"
  time_zone              = "America/Panama"
  alb_5xx_count          = 5
  target_5xx_count       = 5
}

run "the_20_alarms_of_the_app" {
  command = plan

  assert {
    condition     = length(output.alarm_names) == 20 && output.alarm_names["add-memory"] == "alrm-useast2-oecalc-ecs-add-memory-dev"
    error_message = "Expected the 20 alarms with the CloudFormation names."
  }

  assert {
    condition = (
      local.alarms["history-healthy-hosts"].metric.dimensions.TargetGroup == "targetgroup/mock-hist/5" &&
      local.alarms["history-healthy-hosts"].metric.dimensions.LoadBalancer == "app/mock-alb/abc" &&
      local.alarms["ingest-failed-invocations"].metric.dimensions.RuleName == "mock-ingest" &&
      local.alarms["history-write-throttles"].metric.dimensions.TableName == "mock-history"
    )
    error_message = "Unexpected metric dimensions or description."
  }

  assert {
    condition = (
      length(aws_cloudwatch_alarm_mute_rule.night.mute_targets[0].alarm_names) == 6 &&
      contains(aws_cloudwatch_alarm_mute_rule.night.mute_targets[0].alarm_names, "alrm-useast2-oecalc-ecs-alb-5xx-dev")
    )
    error_message = "The night mute covers the five healthy host alarms and the load balancer 5XX one."
  }
}
