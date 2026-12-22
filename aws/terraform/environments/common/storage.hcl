# Ingestion bucket.
locals {
  env_vars = read_terragrunt_config(find_in_parent_folders("env.hcl"))
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/storage"
}

dependency "security" {
  config_path = "../security"
  mock_outputs = {
    kms_key_arn = "arn:aws:kms:us-east-2:111122223333:key/00000000-0000-0000-0000-000000000000"
  }
  mock_outputs_allowed_terraform_commands = ["init", "validate", "plan", "show"]
}

inputs = {
  processed_retention_days = local.env_vars.locals.ingest_processed_retention_days
  rejected_retention_days  = local.env_vars.locals.ingest_rejected_retention_days
  reports_retention_days   = local.env_vars.locals.ingest_reports_retention_days
  force_destroy            = local.env_vars.locals.force_destroy_data

  kms_key_arn = dependency.security.outputs.kms_key_arn
}
