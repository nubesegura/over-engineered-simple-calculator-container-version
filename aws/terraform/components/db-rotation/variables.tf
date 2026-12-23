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
  description = "Retention of the function and migration log groups in days."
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
  description = "Private subnets of both zones, where the function and the migration task run."
}

variable "security_group_id" {
  type        = string
  description = "Jobs security group of the function and of the migration task."
}

variable "master_secret_arn" {
  type        = string
  description = "ARN of the master secret managed by RDS (read by the function and the migration task)."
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

variable "image_repository_url" {
  type        = string
  description = "URL of the migration repository."
}

variable "image_repository_arn" {
  type        = string
  description = "ARN of the migration repository."
}

variable "image_tag" {
  type        = string
  description = "Tag of the migration image (migrate-<content hash>)."

  validation {
    condition     = can(regex("^migrate-[A-Za-z0-9._-]+$", var.image_tag))
    error_message = "image_tag must be migrate-<content hash>."
  }
}

variable "task_cpu" {
  type        = number
  description = "Fargate CPU units of the migration task."
}

variable "task_memory_mb" {
  type        = number
  description = "Fargate memory of the migration task in MiB."
}

variable "db_host" {
  type        = string
  description = "DNS name of the database instance."
}

variable "db_port" {
  type        = number
  description = "Port of the database instance."
}

variable "db_name" {
  type        = string
  description = "Name of the database."
}
