# The 20 alarms of the app: CPU, memory and healthy hosts per service, load balancer and target 5XX, failed invocations
# of the ingest rule and throttles of the history table. The three database alarms live in the database unit, which
# exists only with the postgres data store. Apart from the throttles, every value comes from the CloudFormation alarms
# stack.
locals {
  services = ["add", "sub", "mul", "div", "history"]

  ingest_rule_name = element(split("/", var.ingest_rule_arn), 1)

  # Metric dimensions, taken from ARNs that the edge unit already publishes: app/<name>/<id> from the listener ARN
  # (listener/app/<name>/<id>/<listener id>) and targetgroup/<name>/<id> from each target group ARN.
  load_balancer = join("/", slice(split("/", element(split(":", var.listener_arn), 5)), 1, 4))
  target_groups = { for s in local.services : s => element(split(":", var.target_group_arns[s]), 5) }

  # A restarting service publishes no CPU or memory datapoints (notBreaching); healthy hosts covers that.
  utilization = {
    cpu    = { label = "CPU", metric = "CPUUtilization", threshold = var.service_cpu_percent }
    memory = { label = "Memory", metric = "MemoryUtilization", threshold = var.service_memory_percent }
  }
  service_utilization = merge([for kind, u in local.utilization : {
    for s in local.services : "${s}-${kind}" => {
      descriptor          = "ecs-${s}-${kind}"
      description         = "${u.label} utilization of the ${s} service is above ${u.threshold} percent"
      comparison_operator = "GreaterThanThreshold"
      threshold           = u.threshold
      evaluation_periods  = 3
      datapoints_to_alarm = 3
      treat_missing_data  = "notBreaching"
      metric = {
        namespace   = "AWS/ECS"
        metric_name = u.metric
        statistic   = "Average"
        period      = 300
        dimensions  = { ClusterName = var.cluster_name, ServiceName = var.service_names[s] }
      }
    }
  }]...)

  healthy_hosts = {
    for s in local.services : "${s}-healthy-hosts" => {
      descriptor          = "ecs-${s}-healthy-hosts"
      description         = "The ${s} target group has no healthy target"
      comparison_operator = "LessThanThreshold"
      threshold           = 1
      evaluation_periods  = 3
      datapoints_to_alarm = 3
      treat_missing_data  = "breaching"
      metric = {
        namespace   = "AWS/ApplicationELB"
        metric_name = "HealthyHostCount"
        statistic   = "Minimum"
        period      = 60
        dimensions  = { TargetGroup = local.target_groups[s], LoadBalancer = local.load_balancer }
      }
    }
  }

  # 5XX and ingest rule: no traffic means no errors (notBreaching).
  shared = {
    for name, a in {
      "alb-5xx" = {
        description = "The load balancer itself returned at least ${var.alb_5xx_count} 5XX responses in 5 minutes"
        operator    = "GreaterThanOrEqualToThreshold", threshold = var.alb_5xx_count, periods = 1, datapoints = null
        missing     = "notBreaching", namespace = "AWS/ApplicationELB", metric = "HTTPCode_ELB_5XX_Count"
        statistic   = "Sum", dimensions = { LoadBalancer = local.load_balancer }
      }
      "target-5xx" = {
        description = "The services returned more than ${var.target_5xx_count} 5XX responses in 5 minutes"
        operator    = "GreaterThanThreshold", threshold = var.target_5xx_count, periods = 1, datapoints = null
        missing     = "notBreaching", namespace = "AWS/ApplicationELB", metric = "HTTPCode_Target_5XX_Count"
        statistic   = "Sum", dimensions = { LoadBalancer = local.load_balancer }
      }
      "ingest-failed-invocations" = {
        description = "EventBridge could not start the ingestion task for an uploaded file"
        operator    = "GreaterThanThreshold", threshold = 0, periods = 1, datapoints = null
        missing     = "notBreaching", namespace = "AWS/Events", metric = "FailedInvocations"
        statistic   = "Sum", dimensions = { RuleName = local.ingest_rule_name }
      }
      } : name => {
      descriptor          = "ecs-${name}"
      description         = a.description
      comparison_operator = a.operator
      threshold           = a.threshold
      evaluation_periods  = a.periods
      datapoints_to_alarm = a.datapoints
      treat_missing_data  = a.missing
      metric = {
        namespace   = a.namespace
        metric_name = a.metric
        statistic   = a.statistic
        period      = 300
        dimensions  = a.dimensions
      }
    }
  }

  # Any throttled read or write of the history table.
  history_throttles = {
    for direction, metric_name in { read = "ReadThrottleEvents", write = "WriteThrottleEvents" } : "history-${direction}-throttles" => {
      descriptor                         = "ecs-history-${direction}-throttles"
      description                        = "The history table throttled ${direction} requests"
      comparison_operator                = "GreaterThanThreshold"
      threshold                          = 0
      evaluation_periods                 = 1
      datapoints_to_alarm                = null
      treat_missing_data                 = "notBreaching"
      metric = {
        namespace   = "AWS/DynamoDB"
        metric_name = metric_name
        statistic   = "Sum"
        period      = 60
        dimensions  = { TableName = var.history_table_name }
      }
    }
  }

  alarms = merge(local.service_utilization, local.healthy_hosts, local.shared, local.history_throttles)
}

module "alarms" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/cloudwatch-alarm?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type

  alarms            = local.alarms
  alarm_action_arns = [var.alert_topic_arn]
}

# The services are at 0 at night: the healthy host and load balancer 5XX alarms take no action during the mute. When it
# ends, CloudWatch runs the action of an alarm whose state differs from the one at its start.
resource "aws_cloudwatch_alarm_mute_rule" "night" {
  name        = "amr-${var.region_code}-${var.context}-ecs-night-${var.env_type}"
  description = "Healthy host and load balancer 5XX alarms muted while the services are stopped"

  rule {
    schedule {
      expression = var.mute_schedule
      duration   = var.mute_duration
      timezone   = var.time_zone
    }
  }

  mute_targets {
    alarm_names = [for key in concat(keys(local.healthy_hosts), ["alb-5xx"]) : module.alarms.alarm_names[key]]
  }
}
