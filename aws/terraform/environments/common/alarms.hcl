# CPU, memory and target health per service, load balancer 5XX, database and ingest rule alarms. The queue, NAT
# scheduler and rotation alarms live in their units.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))

  services = ["add", "sub", "mul", "div", "history"]
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/alarms"
}

dependency "security" {
  config_path = "../security"
  mock_outputs = {
    alert_topic_arn = "arn:aws:sns:us-east-2:111122223333:mock-topic"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "cluster" {
  config_path = "../cluster"
  mock_outputs = {
    cluster_name = "mock-cluster"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "services" {
  config_path = "../services"
  mock_outputs = {
    service_names = { for s in local.services : s => "mock-${s}" }
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "edge" {
  config_path = "../edge"
  mock_outputs = {
    listener_arn      = "arn:aws:elasticloadbalancing:us-east-2:111122223333:listener/app/mock/0000000000000000/0000000000000000"
    target_group_arns = { for s in local.services : s => "arn:aws:elasticloadbalancing:us-east-2:111122223333:targetgroup/mock-${s}/0000000000000000" }
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "database" {
  config_path = "../database"
  mock_outputs = {
    identifier = "mock-db"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "ingestion" {
  config_path = "../ingestion"
  mock_outputs = {
    ingest_rule_arn = "arn:aws:events:us-east-2:111122223333:rule/mock-ingest"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

inputs = {
  alert_topic_arn        = dependency.security.outputs.alert_topic_arn
  cluster_name           = dependency.cluster.outputs.cluster_name
  service_names          = dependency.services.outputs.service_names
  listener_arn           = dependency.edge.outputs.listener_arn
  target_group_arns      = dependency.edge.outputs.target_group_arns
  db_instance_identifier = dependency.database.outputs.identifier
  ingest_rule_arn        = dependency.ingestion.outputs.ingest_rule_arn

  service_cpu_percent    = local.env_vars.locals.alarm_service_cpu_percent
  service_memory_percent = local.env_vars.locals.alarm_service_memory_percent
  alb_5xx_count          = local.env_vars.locals.alarm_alb_5xx_count
  target_5xx_count       = local.env_vars.locals.alarm_target_5xx_count
  db_free_storage_bytes  = local.env_vars.locals.alarm_db_free_storage_bytes
  db_connections         = local.env_vars.locals.alarm_db_connections
  db_cpu_percent         = local.env_vars.locals.alarm_db_cpu_percent
}
