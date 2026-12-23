# Ingestion bucket.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/storage"
}

dependency "security" {
  config_path = "../security"
  mock_outputs = {
    kms_key_arn = "arn:aws:kms:us-east-2:111122223333:key/00000000-0000-0000-0000-000000000000"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

inputs = {
  processed_retention_days = local.env_vars.locals.ingest_processed_retention_days
  rejected_retention_days  = local.env_vars.locals.ingest_rejected_retention_days
  reports_retention_days   = local.env_vars.locals.ingest_reports_retention_days
  force_destroy            = local.env_vars.locals.force_destroy_data

  kms_key_arn = dependency.security.outputs.kms_key_arn
}
