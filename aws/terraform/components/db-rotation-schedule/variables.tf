variable "app_secret_arn" {
  type        = string
  description = "ARN of the application secret (never its value)."
}

variable "function_arn" {
  type        = string
  description = "ARN of the rotation function."
}

variable "rotation_schedule_expression" {
  type        = string
  description = "Cron expression (UTC) of the rotation."
}

variable "rotation_window_duration" {
  type        = string
  description = "Length of the rotation window; it cannot cross midnight UTC."
}
