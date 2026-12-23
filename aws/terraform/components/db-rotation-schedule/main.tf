# Rotation schedule of the application secret. Its own unit so that it is applied after the migration: Secrets Manager
# tests the secret when the schedule is created, which needs a value and the database user. The secret block can only
# create a schedule together with the secret.
resource "aws_secretsmanager_secret_rotation" "app" {
  secret_id           = var.app_secret_arn
  rotation_lambda_arn = var.function_arn
  rotate_immediately  = false

  rotation_rules {
    schedule_expression = var.rotation_schedule_expression
    duration            = var.rotation_window_duration
  }
}
