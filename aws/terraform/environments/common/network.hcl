# VPC, subnets, route tables, S3 and DynamoDB endpoints, NAT Elastic IP and security groups.
locals {
  env_vars = read_terragrunt_config(find_in_parent_folders("env.hcl"))
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/network"
}

inputs = {
  vpc_cidr = local.env_vars.locals.vpc_cidr
}
