# DEV environment configuration. Every environment difference lives here; units and common hold none. This tree is
# deployed to dev only (prod stays on CloudFormation). Values equal aws/cloudformation/parameters/dev-us-east-2.json.
locals {
  env        = "dev"
  aws_region = "us-east-2"

  # --- Data store ---
  # dynamodb or postgres (GitHub variable DATA_STORE of the dev environment in the workflows). The services and the
  # ingest task read the store of this value; postgres also needs the database, db-rotation and cache units.
  data_store = get_env("DATA_STORE", "postgres")

  # --- Security ---
  # Baseline permissions boundary that every role carries (owned by the account baseline).
  permissions_boundary_name = "iamp-useast2-baseline-boundary-org"
  # KMS pending-deletion window.
  kms_deletion_window_days = 7
  # EventBridge statement of the key without the source account condition (owner decision).
  kms_allow_events_without_source_account = true

  # --- Alerts ---
  # Environment only: GitHub secret SUPPORT_EMAIL in the workflows, untracked .env (sourced) in local runs.
  # The security unit stops plan and apply when it is empty.
  alert_email = get_env("SUPPORT_EMAIL", "")

  # --- Network ---
  vpc_cidr = "10.20.0.0/16"

  # --- NAT schedule ---
  nat_schedule_enabled = true
  nat_off_schedule     = "cron(0 22 * * ? *)" # 22:00 off
  nat_on_schedule      = "cron(0 8 * * ? *)"  # 08:00 on
  nat_time_zone        = "America/Panama"

  # --- Night stop of the services (nat_time_zone) ---
  # The services go to 0 before the NAT is removed and come back after it is created.
  services_stop_schedule  = "cron(50 21 * * ? *)" # 21:50 to 0 tasks
  services_start_schedule = "cron(15 8 * * ? *)"  # 08:15 to service_desired_count
  # Alarm actions muted from 21:45 to 08:45: it starts before the stop and ends 30 minutes after the start.
  alarm_mute_schedule = "cron(45 21 * * *)" # five fields, as the mute rule takes them
  alarm_mute_duration = "PT11H"

  # --- Ingestion bucket ---
  ingest_processed_retention_days = 30
  ingest_rejected_retention_days  = 30
  ingest_reports_retention_days   = 30

  # --- Database ---
  db_instance_class        = "db.t4g.micro"
  db_multi_az              = false
  db_backup_retention_days = 1
  db_export_engine_logs    = false
  # Delete behavior of a throwaway environment: no protection, no final snapshot, no backups left, changes at once.
  db_deletion_protection      = false
  db_skip_final_snapshot      = true
  db_delete_automated_backups = true
  db_apply_immediately        = true
  force_destroy_data          = true

  # --- Application secret and its rotation ---
  # Dev is destroyed and recreated often: with a recovery window the secret name stays reserved.
  secret_recovery_window_days = 0
  # Window inside the NAT-on hours (14:00 to 22:00 UTC = 09:00 to 17:00 America/Panama).
  rotation_window_start_hour_utc = 14
  rotation_window_duration       = "8h"

  # --- Cache ---
  cache_node_type               = "cache.t4g.micro"
  cache_node_count              = 1
  cache_snapshot_retention_days = 0
  cache_apply_immediately       = true

  # --- Services and ingestion ---
  # Fargate size of each service and ingest task, tasks per service and the only CORS origin.
  task_cpu              = 256
  task_memory_mb        = 512
  service_desired_count = 1
  web_origin            = "https://over-engineered-simple-calculator.dev.nube-segura.com"

  # --- Cluster and edge ---
  # The migration task uses task_cpu and task_memory_mb of the services section.
  enable_container_insights = false
  alb_deletion_protection   = false
  # No web ACL in dev (only prod associates the shared one).
  alb_allow_internet_without_web_acl = true

  # --- Observability ---
  log_retention_days = 14

  # --- Alarm thresholds ---
  alarm_service_cpu_percent    = 80
  alarm_service_memory_percent = 80
  alarm_alb_5xx_count          = 5
  alarm_target_5xx_count       = 5
  alarm_db_free_storage_bytes  = 2147483648
  alarm_db_connections         = 60
  alarm_db_cpu_percent         = 80
}
