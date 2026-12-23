# Rotation schedule of the application secret, applied after the migration.
locals {
  # Mocks in a plan only when the caller asks (review-only, local previews): a deploy never plans with them.
  mock_commands = get_env("TG_ALLOW_MOCKS", "false") == "true" ? ["init", "validate", "plan", "show"] : ["init", "validate"]
  env_vars      = read_terragrunt_config(find_in_parent_folders("env.hcl"))
}

terraform {
  source = "${get_repo_root()}/aws/terraform//components/db-rotation-schedule"
}

dependency "rotation" {
  config_path = "../db-rotation"
  mock_outputs = {
    app_secret_arn = "arn:aws:secretsmanager:us-east-2:111122223333:secret:mock-app"
    function_arn   = "arn:aws:lambda:us-east-2:111122223333:function:mock-rotation"
  }
  mock_outputs_allowed_terraform_commands = local.mock_commands
}

inputs = {
  app_secret_arn = dependency.rotation.outputs.app_secret_arn
  function_arn   = dependency.rotation.outputs.function_arn

  # Days fixed in the expression: gaps of 3 days (4 at the end of 31-day months).
  rotation_schedule_expression = "cron(0 ${local.env_vars.locals.rotation_window_start_hour_utc} 1,4,7,10,13,16,19,22,25,28 * ? *)"
  rotation_window_duration     = local.env_vars.locals.rotation_window_duration
}
