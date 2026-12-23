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

variable "enable_container_insights" {
  type        = bool
  description = "Container Insights on the cluster (prod only)."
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

variable "log_retention_days" {
  type        = number
  description = "Retention of the migration log group in days."
}

variable "permissions_boundary_name" {
  type        = string
  description = "Name of the permissions boundary that every role carries."
}

variable "kms_key_arn" {
  type        = string
  description = "ARN of the environment key."
}

variable "master_secret_arn" {
  type        = string
  description = "ARN of the master secret managed by RDS."
}

variable "app_secret_arn" {
  type        = string
  description = "ARN of the application secret."
}

variable "rotation_role_arn" {
  type        = string
  description = "ARN of the rotation function role (the other reader of the master secret)."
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

variable "job_subnet_ids" {
  type        = list(string)
  description = "Private subnets of the migration task."
}

variable "job_security_group_id" {
  type        = string
  description = "Security group of the migration task."
}
