# PostgreSQL instance, the rotation of its managed master secret and its three alarms.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))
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
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

dependency "security" {
  config_path = "../security"
  mock_outputs = {
    kms_key_arn     = "arn:aws:kms:us-east-2:111122223333:key/00000000-0000-0000-0000-000000000000"
    alert_topic_arn = "arn:aws:sns:us-east-2:111122223333:mock-topic"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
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

  alert_topic_arn       = dependency.security.outputs.alert_topic_arn
  db_free_storage_bytes = local.env_vars.locals.alarm_db_free_storage_bytes
  db_connections        = local.env_vars.locals.alarm_db_connections
  db_cpu_percent        = local.env_vars.locals.alarm_db_cpu_percent
}
