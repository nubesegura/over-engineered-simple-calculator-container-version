# PostgreSQL instance and the rotation of its managed master secret.
locals {
  env_vars = read_terragrunt_config(find_in_parent_folders("env.hcl"))
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/database"
}

dependency "network" {
  config_path = "../network"
  mock_outputs = {
    private_subnet_ids   = ["subnet-00000000000000000", "subnet-11111111111111111"]
    db_security_group_id = "sg-00000000000000000"
  }
  mock_outputs_allowed_terraform_commands = ["init", "validate", "plan", "show"]
}

dependency "security" {
  config_path = "../security"
  mock_outputs = {
    kms_key_arn = "arn:aws:kms:us-east-2:111122223333:key/00000000-0000-0000-0000-000000000000"
  }
  mock_outputs_allowed_terraform_commands = ["init", "validate", "plan", "show"]
}

inputs = {
  instance_class           = local.env_vars.locals.db_instance_class
  multi_az                 = local.env_vars.locals.db_multi_az
  backup_retention_days    = local.env_vars.locals.db_backup_retention_days
  deletion_protection      = local.env_vars.locals.db_deletion_protection
  skip_final_snapshot      = local.env_vars.locals.db_skip_final_snapshot
  delete_automated_backups = local.env_vars.locals.db_delete_automated_backups
  apply_immediately        = local.env_vars.locals.db_apply_immediately
  export_engine_logs       = local.env_vars.locals.db_export_engine_logs
  log_retention_days       = local.env_vars.locals.log_retention_days

  subnet_ids        = dependency.network.outputs.private_subnet_ids
  security_group_id = dependency.network.outputs.db_security_group_id
  kms_key_arn       = dependency.security.outputs.kms_key_arn
}
