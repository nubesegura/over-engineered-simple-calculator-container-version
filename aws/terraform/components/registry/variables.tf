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
  description = "Key ARN (not an alias) of the environment key."
}

variable "force_delete" {
  type        = bool
  description = "Delete repositories that still hold images when destroyed (dev only)."
  default     = false
}

variable "images_to_keep" {
  type        = number
  description = "Images kept in each service repository."
  default     = 5
}

variable "migrate_images_to_keep" {
  type        = number
  description = "Images kept in the migration repository."
  default     = 3
}
