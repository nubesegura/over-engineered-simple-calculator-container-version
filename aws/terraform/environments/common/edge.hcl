# Load balancer with its listeners, target groups, rules and the published alias target.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))

  # GitHub environment variables in the workflows, shell variables in local runs.
  cognito_user_pool_id  = get_env("COGNITO_USER_POOL_ID", "")
  cognito_app_client_id = get_env("COGNITO_APP_CLIENT_ID", "")

  # Commands that never write accept placeholders; plan and apply stop without the real values.
  offline = contains(["init", "validate", "output", "show", "destroy", "state"], get_terraform_command())
  missing = "set COGNITO_USER_POOL_ID and COGNITO_APP_CLIENT_ID before plan or apply"
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/edge"
}

dependency "network" {
  config_path = "../network"
  mock_outputs = {
    vpc_id                = "vpc-00000000000000000"
    public_subnet_ids     = ["subnet-00000000000000000", "subnet-11111111111111111"]
    alb_security_group_id = "sg-00000000000000000"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

inputs = {
  vpc_id                = dependency.network.outputs.vpc_id
  public_subnet_ids     = dependency.network.outputs.public_subnet_ids
  alb_security_group_id = dependency.network.outputs.alb_security_group_id

  cognito_user_pool_id  = local.cognito_user_pool_id != "" ? local.cognito_user_pool_id : local.offline ? "us-east-2_placeholder" : tonumber(local.missing)
  cognito_app_client_id = local.cognito_app_client_id != "" ? local.cognito_app_client_id : local.offline ? "placeholder" : tonumber(local.missing)

  access_logs_prefix             = "over-engineered-simple-calculator-container-version/${local.env_vars.locals.env}"
  deletion_protection            = local.env_vars.locals.alb_deletion_protection
  allow_internet_without_web_acl = local.env_vars.locals.alb_allow_internet_without_web_acl
}
