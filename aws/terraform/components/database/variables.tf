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

variable "subnet_ids" {
  type        = list(string)
  description = "Private subnets of both zones."
}

variable "security_group_id" {
  type        = string
  description = "Security group of the database."
}

variable "kms_key_arn" {
  type        = string
  description = "Key ARN (not an alias) of the environment key (storage and master secret)."
}

variable "engine_major_version" {
  type        = string
  description = "PostgreSQL major version."
  default     = "17"
}

variable "instance_class" {
  type        = string
  description = "Instance class."
}

variable "allocated_storage" {
  type        = number
  description = "Allocated gp3 storage in GB."
  default     = 20
}

variable "multi_az" {
  type        = bool
  description = "Standby copy in a second zone."
}

variable "database_port" {
  type        = number
  description = "PostgreSQL port."
  default     = 5432
}

variable "db_name" {
  type        = string
  description = "Name of the initial database."
  default     = "calculator"
}

variable "master_username" {
  type        = string
  description = "Master user name (custom, never the engine default)."
  default     = "calcadmin"
}

variable "master_rotation_days" {
  type        = number
  description = "Days between rotations of the master secret managed by RDS."
  default     = 3
}

variable "backup_retention_days" {
  type        = number
  description = "Automated backup retention in days."
}

variable "deletion_protection" {
  type        = bool
  description = "Deletion protection of the instance."
  default     = true
}

variable "skip_final_snapshot" {
  type        = bool
  description = "Delete the instance without a final snapshot (data loss)."
  default     = false
}

variable "delete_automated_backups" {
  type        = bool
  description = "Remove the automated backups together with the instance."
  default     = false
}

variable "apply_immediately" {
  type        = bool
  description = "Apply changes at once instead of in the maintenance window."
  default     = false
}

variable "export_engine_logs" {
  type        = bool
  description = "Ship the postgresql and upgrade logs to CloudWatch Logs."
}

variable "log_retention_days" {
  type        = number
  description = "Retention of the engine log groups in days."
}

variable "alert_topic_arn" {
  type        = string
  description = "Alerts topic, the action of every alarm."
}

variable "db_free_storage_bytes" {
  type        = number
  description = "Free database storage in bytes below which the alarm is raised."
}

variable "db_connections" {
  type        = number
  description = "Database connections above which the alarm is raised."
}

variable "db_cpu_percent" {
  type        = number
  description = "Average database CPU percent that raises the alarm."
}
