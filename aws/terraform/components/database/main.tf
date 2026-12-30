# PostgreSQL instance with its subnet group, parameter group (TLS required) and the master secret that RDS creates and
# rotates. No password goes through Terraform: the state holds the secret ARN only. Only the migration job and the
# rotation function use the master user; services use the limited application user.
module "database" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/rds-postgres?ref=v1.0.0"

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

# Storage, connections and CPU. A database that stops reporting is a problem (breaching).
locals {
  db_alarms = {
    for name, a in {
      "db-free-storage" = {
        description = "The database has less than ${var.db_free_storage_bytes} bytes of free storage"
        operator    = "LessThanThreshold", threshold = var.db_free_storage_bytes, periods = 1, datapoints = null
        metric      = "FreeStorageSpace", statistic = "Minimum"
      }
      "db-connections" = {
        description = "The database has more than ${var.db_connections} connections"
        operator    = "GreaterThanThreshold", threshold = var.db_connections, periods = 2, datapoints = null
        metric      = "DatabaseConnections", statistic = "Maximum"
      }
      "db-cpu" = {
        description = "Database CPU utilization is above ${var.db_cpu_percent} percent"
        operator    = "GreaterThanThreshold", threshold = var.db_cpu_percent, periods = 3, datapoints = 3
        metric      = "CPUUtilization", statistic = "Average"
      }
      } : name => {
      descriptor          = "ecs-${name}"
      description         = a.description
      comparison_operator = a.operator
      threshold           = a.threshold
      evaluation_periods  = a.periods
      datapoints_to_alarm = a.datapoints
      treat_missing_data  = "breaching"
      metric = {
        namespace   = "AWS/RDS"
        metric_name = a.metric
        statistic   = a.statistic
        period      = 300
        dimensions  = { DBInstanceIdentifier = module.database.identifier }
      }
    }
  }
}

module "alarms" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/cloudwatch-alarm?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type

  alarms            = local.db_alarms
  alarm_action_arns = [var.alert_topic_arn]
}
