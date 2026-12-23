# NAT scheduler function, its schedules and its errors alarm. The NAT gateway is not in the state.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))

  # Function package, built and uploaded before the plan (the zip holds the `sam build` output of the function):
  #   TG_NAT_SCHEDULER_ZIP  absolute path of the zip
  #   TG_ARTIFACT_BUCKET    name read from SSM /addons/org/sam-artifacts/bucket-name
  # Upload it to the key below (the SHA-256 in hex of the zip) before applying.
  zip    = get_env("TG_NAT_SCHEDULER_ZIP", "")
  bucket = get_env("TG_ARTIFACT_BUCKET", "")
  prefix = "over-engineered-simple-calculator-container-version/${local.env_vars.locals.env}/nat-scheduler"

  # Commands that never write the function accept placeholders; plan and apply stop without the real values.
  offline = contains(["init", "validate", "output", "show", "destroy", "state"], get_terraform_command())
  missing = "set TG_NAT_SCHEDULER_ZIP and TG_ARTIFACT_BUCKET before plan or apply"
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/nat-scheduler"
}

dependency "network" {
  config_path = "../network"
  mock_outputs = {
    nat_public_subnet_id   = "subnet-00000000000000000"
    private_route_table_id = "rtb-00000000000000000"
    nat_eip_allocation_id  = "eipalloc-00000000000000000"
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

inputs = {
  permissions_boundary_name = local.env_vars.locals.permissions_boundary_name
  log_retention_days        = local.env_vars.locals.log_retention_days
  off_schedule              = local.env_vars.locals.nat_off_schedule
  on_schedule               = local.env_vars.locals.nat_on_schedule
  time_zone                 = local.env_vars.locals.nat_time_zone
  schedule_enabled          = local.env_vars.locals.nat_schedule_enabled

  public_subnet_id       = dependency.network.outputs.nat_public_subnet_id
  private_route_table_id = dependency.network.outputs.private_route_table_id
  eip_allocation_id      = dependency.network.outputs.nat_eip_allocation_id
  kms_key_arn            = dependency.security.outputs.kms_key_arn
  alert_topic_arn        = dependency.security.outputs.alert_topic_arn
  dead_letter_queue_arn  = dependency.security.outputs.dead_letter_queue_arn

  artifact = {
    bucket     = local.bucket != "" ? local.bucket : local.offline ? "placeholder-artifacts" : tonumber(local.missing)
    key        = local.zip != "" ? "${local.prefix}/${filesha256(local.zip)}.zip" : local.offline ? "placeholder.zip" : tonumber(local.missing)
    sha256_b64 = local.zip != "" ? filebase64sha256(local.zip) : local.offline ? base64sha256("placeholder") : tonumber(local.missing)
  }
}
