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

variable "vpc_id" {
  type        = string
  description = "VPC of the cache security group."
}

variable "subnet_ids" {
  type        = list(string)
  description = "Private subnets of both zones."
}

variable "svc_security_group_id" {
  type        = string
  description = "Services security group, the only client of the cache."
}

variable "engine_version" {
  type        = string
  description = "Redis OSS engine version."
  default     = "7.1"
}

variable "node_type" {
  type        = string
  description = "ElastiCache node type."
}

variable "cache_node_count" {
  type        = number
  description = "Number of nodes: 1 has no replica and no failover."
}

variable "cache_port" {
  type        = number
  description = "Port for Redis client connections."
  default     = 6379
}

variable "snapshot_retention_days" {
  type        = number
  description = "Days that automatic snapshots are kept; 0 turns them off."
}

variable "apply_immediately" {
  type        = bool
  description = "Apply changes at once instead of in the maintenance window."
  default     = false
}
