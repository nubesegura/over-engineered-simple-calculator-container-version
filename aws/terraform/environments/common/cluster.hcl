# ECS cluster.
terraform {
  source = "${get_repo_root()}/aws/terraform//components/cluster"
}

locals {
  env_vars = read_terragrunt_config(find_in_parent_folders("env.hcl"))
}

inputs = {
  enable_container_insights = local.env_vars.locals.enable_container_insights
}
