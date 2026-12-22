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

variable "off_schedule" {
  type        = string
  description = "Schedule expression that removes the NAT gateway."
}

variable "on_schedule" {
  type        = string
  description = "Schedule expression that creates the NAT gateway."
}

variable "time_zone" {
  type        = string
  description = "IANA time zone of both schedules."
}

variable "schedule_enabled" {
  type        = bool
  description = "Whether both schedules run."
}

variable "public_subnet_id" {
  type        = string
  description = "Public subnet where the function creates the NAT gateway."
}

variable "private_route_table_id" {
  type        = string
  description = "Route table whose default route the function manages."
}

variable "eip_allocation_id" {
  type        = string
  description = "Allocation id of the Elastic IP of the NAT gateway."
}

variable "kms_key_arn" {
  type        = string
  description = "ARN of the environment key (dead-letter queue encryption)."
}

variable "dead_letter_queue_arn" {
  type        = string
  description = "ARN of the dead-letter queue of the schedules and the function."
}

variable "alert_topic_arn" {
  type        = string
  description = "ARN of the alerts topic (alarm action)."
}

variable "artifact" {
  type        = object({ bucket = string, key = string, sha256_b64 = string })
  description = "Uploaded function package and its SHA-256 (base64)."
}
