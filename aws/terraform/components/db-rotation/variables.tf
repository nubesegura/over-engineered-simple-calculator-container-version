variable "context" {
  type        = string
  description = "Functional context shared by every resource of the workload (naming segment)."
}

variable "region_code" {
  type        = string
  description = "Region code without dashes (naming segment)."
}

variable "env_type" {
  type        = string
  description = "Environment type, always the last segment of every name."
}

variable "permissions_boundary_name" {
  type        = string
  description = "Name of the baseline permissions boundary that every role carries."
}

variable "log_retention_days" {
  type        = number
  description = "Retention of the function log group in days."
}

variable "kms_key_arn" {
  type        = string
  description = "ARN of the environment key (application secret)."
}

variable "alert_topic_arn" {
  type        = string
  description = "ARN of the alerts topic (alarm action and failed-rotation target)."
}

variable "dead_letter_queue_arn" {
  type        = string
  description = "ARN of the dead-letter queue of the failed-rotation rule target."
}

variable "subnet_ids" {
  type        = list(string)
  description = "Private subnets of both zones, where the function runs."
}

variable "security_group_id" {
  type        = string
  description = "Jobs security group of the function."
}

variable "master_secret_arn" {
  type        = string
  description = "ARN of the master secret managed by RDS (read only by the function)."
}

variable "master_secret_name" {
  type        = string
  description = "Name of the master secret without the random suffix (failed-rotation rule)."
}

variable "artifact" {
  type        = object({ bucket = string, key = string, sha256_b64 = string })
  description = "Uploaded function package and its SHA-256 (base64)."
}

variable "secret_recovery_window_days" {
  type        = number
  description = "Recovery window of the deleted secret; 0 deletes it at once."
  default     = 30
}

variable "rotation_schedule_expression" {
  type        = string
  description = "Cron expression (UTC) of the rotation."
}

variable "rotation_window_duration" {
  type        = string
  description = "Length of the rotation window; it cannot cross midnight UTC."
}

variable "rotation_enabled" {
  type        = bool
  description = "Configure the rotation of the application secret; only once the database user exists."
  default     = false
}
