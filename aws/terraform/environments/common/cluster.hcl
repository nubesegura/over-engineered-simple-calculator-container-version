# ECS cluster, migration task and the policy of the master secret.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))

  # Content hash of the migration image, as aws/scripts/images.py computes it (migration_tag()).
  migration_tag = get_env("MIGRATION_IMAGE_TAG", "")

  # Commands that never write accept a placeholder; plan and apply stop without the real tag.
  offline = contains(["init", "validate", "output", "show", "destroy", "state"], get_terraform_command())
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/cluster"
}

dependency "network" {
  config_path = "../network"
  mock_outputs = {
    private_subnet_ids    = ["subnet-00000000000000000", "subnet-11111111111111111"]
    job_security_group_id = "sg-00000000000000000"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "security" {
  config_path = "../security"
  mock_outputs = {
    kms_key_arn = "arn:aws:kms:us-east-2:111122223333:key/00000000-0000-0000-0000-000000000000"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "registry" {
  config_path = "../registry"
  mock_outputs = {
    repository_urls = { migrate = "111122223333.dkr.ecr.us-east-2.amazonaws.com/mock-migrate" }
    repository_arns = { migrate = "arn:aws:ecr:us-east-2:111122223333:repository/mock-migrate" }
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "database" {
  config_path = "../database"
  mock_outputs = {
    address           = "mock-db.example.internal"
    port              = 5432
    db_name           = "calculator"
    master_secret_arn = "arn:aws:secretsmanager:us-east-2:111122223333:secret:rds!db-mock"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "rotation" {
  config_path = "../db-rotation"
  mock_outputs = {
    app_secret_arn    = "arn:aws:secretsmanager:us-east-2:111122223333:secret:mock-app"
    function_role_arn = "arn:aws:iam::111122223333:role/mock-rotation"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

inputs = {
  enable_container_insights = local.env_vars.locals.enable_container_insights
  log_retention_days        = local.env_vars.locals.log_retention_days
  permissions_boundary_name = local.env_vars.locals.permissions_boundary_name
  task_cpu                  = local.env_vars.locals.task_cpu
  task_memory_mb            = local.env_vars.locals.task_memory_mb

  image_repository_url = dependency.registry.outputs.repository_urls["migrate"]
  image_repository_arn = dependency.registry.outputs.repository_arns["migrate"]
  image_tag = (
    local.migration_tag != "" ? local.migration_tag :
    local.offline ? "migrate-placeholder" : tonumber("set MIGRATION_IMAGE_TAG before plan or apply")
  )

  kms_key_arn       = dependency.security.outputs.kms_key_arn
  master_secret_arn = dependency.database.outputs.master_secret_arn
  app_secret_arn    = dependency.rotation.outputs.app_secret_arn
  rotation_role_arn = dependency.rotation.outputs.function_role_arn
  db_host           = dependency.database.outputs.address
  db_port           = dependency.database.outputs.port
  db_name           = dependency.database.outputs.db_name

  job_subnet_ids        = dependency.network.outputs.private_subnet_ids
  job_security_group_id = dependency.network.outputs.job_security_group_id
}
