# Application secret, rotation function with its errors alarm, the failed-rotation rule, the migration task and the
# policy of the master secret.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))

  # Function package, built and uploaded before the plan (the zip holds the `sam build` output of the function):
  #   TG_DB_ROTATION_ZIP   absolute path of the zip
  #   TG_ARTIFACT_BUCKET   name read from SSM /addons/org/sam-artifacts/bucket-name
  # Upload it to the key below (the SHA-256 in hex of the zip) before applying.
  zip    = get_env("TG_DB_ROTATION_ZIP", "")
  bucket = get_env("TG_ARTIFACT_BUCKET", "")
  prefix = "over-engineered-simple-calculator-container-version/${local.env_vars.locals.env}/db-rotation"

  # Content hash of the migration image, as aws/scripts/images.py computes it (migration_tag()).
  migration_tag = get_env("MIGRATION_IMAGE_TAG", "")

  # Commands that never write the function accept placeholders; plan and apply stop without the real values.
  offline = contains(["init", "validate", "output", "show", "destroy", "state"], get_terraform_command())
  missing = "set TG_DB_ROTATION_ZIP and TG_ARTIFACT_BUCKET before plan or apply"
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/db-rotation"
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
    kms_key_arn           = "arn:aws:kms:us-east-2:111122223333:key/00000000-0000-0000-0000-000000000000"
    alert_topic_arn       = "arn:aws:sns:us-east-2:111122223333:mock-topic"
    dead_letter_queue_arn = "arn:aws:sqs:us-east-2:111122223333:mock-queue"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "database" {
  config_path = "../database"
  mock_outputs = {
    master_secret_arn  = "arn:aws:secretsmanager:us-east-2:111122223333:secret:rds!db-mock"
    master_secret_name = "rds!db-mock"
    address            = "mock-db.example.internal"
    port               = 5432
    db_name            = "calculator"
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

inputs = {
  permissions_boundary_name   = local.env_vars.locals.permissions_boundary_name
  log_retention_days          = local.env_vars.locals.log_retention_days
  secret_recovery_window_days = local.env_vars.locals.secret_recovery_window_days

  task_cpu       = local.env_vars.locals.task_cpu
  task_memory_mb = local.env_vars.locals.task_memory_mb

  image_repository_url = dependency.registry.outputs.repository_urls["migrate"]
  image_repository_arn = dependency.registry.outputs.repository_arns["migrate"]
  image_tag = (
    local.migration_tag != "" ? local.migration_tag :
    local.offline ? "migrate-placeholder" : tonumber("set MIGRATION_IMAGE_TAG before plan or apply")
  )
  db_host = dependency.database.outputs.address
  db_port = dependency.database.outputs.port
  db_name = dependency.database.outputs.db_name

  subnet_ids            = dependency.network.outputs.private_subnet_ids
  security_group_id     = dependency.network.outputs.job_security_group_id
  kms_key_arn           = dependency.security.outputs.kms_key_arn
  alert_topic_arn       = dependency.security.outputs.alert_topic_arn
  dead_letter_queue_arn = dependency.security.outputs.dead_letter_queue_arn
  master_secret_arn     = dependency.database.outputs.master_secret_arn
  master_secret_name    = dependency.database.outputs.master_secret_name

  artifact = {
    bucket     = local.bucket != "" ? local.bucket : local.offline ? "placeholder-artifacts" : tonumber(local.missing)
    key        = local.zip != "" ? "${local.prefix}/${filesha256(local.zip)}.zip" : local.offline ? "placeholder.zip" : tonumber(local.missing)
    sha256_b64 = local.zip != "" ? filebase64sha256(local.zip) : local.offline ? base64sha256("placeholder") : tonumber(local.missing)
  }
}
