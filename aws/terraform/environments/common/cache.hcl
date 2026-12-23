# Redis read cache, its security group and the services egress rule to it.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/cache"
}

dependency "network" {
  config_path = "../network"
  mock_outputs = {
    vpc_id                = "vpc-00000000000000000"
    private_subnet_ids    = ["subnet-00000000000000000", "subnet-11111111111111111"]
    svc_security_group_id = "sg-00000000000000000"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

inputs = {
  node_type               = local.env_vars.locals.cache_node_type
  cache_node_count        = local.env_vars.locals.cache_node_count
  snapshot_retention_days = local.env_vars.locals.cache_snapshot_retention_days
  apply_immediately       = local.env_vars.locals.cache_apply_immediately

  vpc_id                = dependency.network.outputs.vpc_id
  subnet_ids            = dependency.network.outputs.private_subnet_ids
  svc_security_group_id = dependency.network.outputs.svc_security_group_id
}
