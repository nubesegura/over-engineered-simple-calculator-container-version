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

variable "kms_key_arn" {
  type        = string
  description = "ARN of the environment key (bucket encryption)."
}

variable "processed_retention_days" {
  type        = number
  description = "Days before objects under processed/ expire."
}

variable "rejected_retention_days" {
  type        = number
  description = "Days before objects under rejected/ expire."
}

variable "reports_retention_days" {
  type        = number
  description = "Days before objects under reports/ expire."
}

variable "noncurrent_retention_days" {
  type        = number
  description = "Days before noncurrent object versions expire."
  default     = 30
}

variable "force_destroy" {
  type        = bool
  description = "Delete every object and version when the bucket is destroyed (data loss)."
  default     = false
}
