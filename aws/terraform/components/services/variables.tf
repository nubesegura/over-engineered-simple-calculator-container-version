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
  description = "Retention of the task log groups in days."
}

variable "cpu" {
  type        = number
  description = "Fargate CPU units of each task."
}

variable "memory_mb" {
  type        = number
  description = "Fargate memory of each task in MiB."
}

variable "image_tag" {
  type        = string
  description = "Image tag (the commit SHA) of the task definitions."

  validation {
    condition     = can(regex("^[A-Za-z0-9._-]+$", var.image_tag)) && var.image_tag != "latest"
    error_message = "image_tag must be the commit SHA of the images."
  }
}

variable "web_origin" {
  type        = string
  description = "Origin of the web page, the only CORS origin."
}

variable "cluster_arn" {
  type        = string
  description = "ARN of the ECS cluster."
}

variable "subnet_ids" {
  type        = list(string)
  description = "Private subnets of both zones."
}

variable "security_group_id" {
  type        = string
  description = "Security group of the tasks."
}

variable "kms_key_arn" {
  type        = string
  description = "ARN of the environment key."
}

variable "alert_topic_arn" {
  type        = string
  description = "ARN of the alerts topic."
}

variable "app_secret_arn" {
  type        = string
  description = "ARN of the application secret (never its value)."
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

variable "desired_count" {
  type        = number
  description = "Tasks of each service."
}

variable "redis_host" {
  type        = string
  description = "Primary endpoint address of the cache."
}

variable "redis_port" {
  type        = number
  description = "Primary endpoint port of the cache."
}

variable "repository_urls" {
  type        = map(string)
  description = "Image repository URL by service."
}

variable "repository_arns" {
  type        = map(string)
  description = "Image repository ARN by service."
}

variable "target_group_arns" {
  type        = map(string)
  description = "Load balancer target group ARN by service."
}
