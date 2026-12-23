# The five HTTP services: task definitions, roles, log groups and ECS services behind the load balancer.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))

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

dependency "database" {
  config_path = "../database"
  mock_outputs = {
    address = "mock-db.example.internal"
    port    = 5432
    db_name = "calculator"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "rotation" {
  config_path = "../db-rotation"
  mock_outputs = {
    app_secret_arn = "arn:aws:secretsmanager:us-east-2:111122223333:secret:mock-app"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "cache" {
  config_path = "../cache"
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

  cluster_arn       = dependency.cluster.outputs.cluster_arn
  subnet_ids        = dependency.network.outputs.private_subnet_ids
  security_group_id = dependency.network.outputs.svc_security_group_id
  kms_key_arn       = dependency.security.outputs.kms_key_arn
  alert_topic_arn   = dependency.security.outputs.alert_topic_arn
  app_secret_arn    = dependency.rotation.outputs.app_secret_arn
  db_host           = dependency.database.outputs.address
  db_port           = dependency.database.outputs.port
  db_name           = dependency.database.outputs.db_name
  redis_host        = dependency.cache.outputs.redis_endpoint_address
  redis_port        = dependency.cache.outputs.redis_port
  repository_urls   = dependency.registry.outputs.repository_urls
  repository_arns   = dependency.registry.outputs.repository_arns
  target_group_arns = dependency.edge.outputs.target_group_arns
}
