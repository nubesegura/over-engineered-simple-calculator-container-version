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

variable "vpc_cidr" {
  type        = string
  description = "IPv4 CIDR block of the VPC, a /16 (subnets are /24 slices of it)."
}

variable "task_port" {
  type        = number
  description = "Port where the tasks serve HTTPS (load balancer to services)."
  default     = 8443
}

variable "database_port" {
  type        = number
  description = "PostgreSQL port."
  default     = 5432
}
