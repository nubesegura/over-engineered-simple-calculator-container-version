# The five HTTP services: task definitions, roles, log groups, ECS services behind the load balancer and their night
# schedules.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))

  # With dynamodb the PostgreSQL units are not applied: their dependencies are not read and their inputs are null.
  data_store = local.env_vars.locals.data_store
  postgres   = local.data_store == "postgres"

  # Images are built and pushed before the plan, tagged with the commit SHA.
  image_tag = get_env("IMAGE_TAG", "")

  # Commands that never write anything accept a placeholder; plan and apply stop without the real tag.
  offline = contains(["init", "validate", "output", "show", "destroy", "state"], get_terraform_command())

  services = ["add", "sub", "mul", "div", "history"]
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/services"
}

dependency "network" {
  config_path = "../network"
  mock_outputs = {
    private_subnet_ids    = ["subnet-00000000000000000", "subnet-11111111111111111"]
    svc_security_group_id = "sg-00000000000000000"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "security" {
  config_path = "../security"
  mock_outputs = {
    kms_key_arn     = "arn:aws:kms:us-east-2:111122223333:key/00000000-0000-0000-0000-000000000000"
    alert_topic_arn = "arn:aws:sns:us-east-2:111122223333:mock-topic"

    dead_letter_queue_arn = "arn:aws:sqs:us-east-2:111122223333:mock-queue"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "registry" {
  config_path = "../registry"
  mock_outputs = {
    repository_urls = { for s in local.services : s => "111122223333.dkr.ecr.us-east-2.amazonaws.com/mock-${s}" }
    repository_arns = { for s in local.services : s => "arn:aws:ecr:us-east-2:111122223333:repository/mock-${s}" }
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "history_store" {
  config_path = "../history-store"
  mock_outputs = {
    table_name  = "mock-history"
    table_arn   = "arn:aws:dynamodb:us-east-2:111122223333:table/mock-history"
    kms_key_arn = "arn:aws:kms:us-east-2:111122223333:key/11111111-1111-1111-1111-111111111111"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "database" {
  config_path = "../database"
  enabled     = local.postgres
  mock_outputs = {
    address = "mock-db.example.internal"
    port    = 5432
    db_name = "calculator"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "rotation" {
  config_path = "../db-rotation"
  enabled     = local.postgres
  mock_outputs = {
    app_secret_arn = "arn:aws:secretsmanager:us-east-2:111122223333:secret:mock-app"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "cache" {
  config_path = "../cache"
  enabled     = local.postgres
  mock_outputs = {
    redis_endpoint_address = "mock-cache.example.internal"
    redis_port             = 6379
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "cluster" {
  config_path = "../cluster"
  mock_outputs = {
    cluster_arn = "arn:aws:ecs:us-east-2:111122223333:cluster/mock-cluster"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

# Also orders the apply: a target group must be behind a listener before its service exists.
dependency "edge" {
  config_path = "../edge"
  mock_outputs = {
    target_group_arns = { for s in local.services : s => "arn:aws:elasticloadbalancing:us-east-2:111122223333:targetgroup/mock-${s}/0000000000000000" }
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

inputs = {
  permissions_boundary_name = local.env_vars.locals.permissions_boundary_name
  log_retention_days        = local.env_vars.locals.log_retention_days
  cpu                       = local.env_vars.locals.task_cpu
  memory_mb                 = local.env_vars.locals.task_memory_mb
  desired_count             = local.env_vars.locals.service_desired_count
  web_origin                = local.env_vars.locals.web_origin
  image_tag                 = local.image_tag != "" ? local.image_tag : local.offline ? "placeholder" : tonumber("set IMAGE_TAG (the commit SHA of the pushed images) before plan or apply")

  data_store          = local.data_store
  history_table_name  = dependency.history_store.outputs.table_name
  history_table_arn   = dependency.history_store.outputs.table_arn
  history_kms_key_arn = dependency.history_store.outputs.kms_key_arn

  cluster_arn       = dependency.cluster.outputs.cluster_arn
  subnet_ids        = dependency.network.outputs.private_subnet_ids
  security_group_id = dependency.network.outputs.svc_security_group_id
  kms_key_arn       = dependency.security.outputs.kms_key_arn
  alert_topic_arn   = dependency.security.outputs.alert_topic_arn
  app_secret_arn    = local.postgres ? dependency.rotation.outputs.app_secret_arn : null
  db_host           = local.postgres ? dependency.database.outputs.address : null
  db_port           = local.postgres ? dependency.database.outputs.port : null
  db_name           = local.postgres ? dependency.database.outputs.db_name : null
  redis_host        = local.postgres ? dependency.cache.outputs.redis_endpoint_address : null
  redis_port        = local.postgres ? dependency.cache.outputs.redis_port : null
  repository_urls   = dependency.registry.outputs.repository_urls
  repository_arns   = dependency.registry.outputs.repository_arns
  target_group_arns = dependency.edge.outputs.target_group_arns

  dead_letter_queue_arn = dependency.security.outputs.dead_letter_queue_arn
  stop_schedule         = local.env_vars.locals.services_stop_schedule
  start_schedule        = local.env_vars.locals.services_start_schedule
  time_zone             = local.env_vars.locals.nat_time_zone
}
