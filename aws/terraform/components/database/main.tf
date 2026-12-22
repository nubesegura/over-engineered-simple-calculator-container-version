# PostgreSQL instance with its subnet group, parameter group (TLS required) and the master secret that RDS creates and
# rotates. No password goes through Terraform: the state holds the secret ARN only. Only the migration job and the
# rotation function use the master user; services use the limited application user.
module "database" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/rds-postgres?ref=v0.3.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs"

  subnet_ids         = var.subnet_ids
  security_group_ids = [var.security_group_id]
  kms_key_arn        = var.kms_key_arn

  engine_major_version = var.engine_major_version
  instance_class       = var.instance_class
  allocated_storage    = var.allocated_storage
  multi_az             = var.multi_az
  port                 = var.database_port
  db_name              = var.db_name
  master_username      = var.master_username
  master_rotation_days = var.master_rotation_days

  # The delete settings must be applied before the destroy that uses them.
  backup_retention_days    = var.backup_retention_days
  deletion_protection      = var.deletion_protection
  skip_final_snapshot      = var.skip_final_snapshot
  delete_automated_backups = var.delete_automated_backups
  apply_immediately        = var.apply_immediately

  export_engine_logs = var.export_engine_logs
  log_retention_days = var.log_retention_days
}
