# DEV environment configuration. Every environment difference lives here; units and common hold none. This tree is
# deployed to dev only (prod stays on CloudFormation). Values equal aws/cloudformation/parameters/dev-us-east-2.json.
locals {
  env        = "dev"
  aws_region = "us-east-2"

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

  # --- Observability ---
  log_retention_days = 14
}
