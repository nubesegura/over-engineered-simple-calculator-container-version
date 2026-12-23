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
  description = "VPC of the target groups."
}

variable "public_subnet_ids" {
  type        = list(string)
  description = "Public subnets of both zones."
}

variable "alb_security_group_id" {
  type        = string
  description = "Security group of the load balancer."
}

variable "task_port" {
  type        = number
  description = "HTTPS port of the service containers (security group rules of the network unit)."
  default     = 8443
}

variable "cognito_user_pool_id" {
  type        = string
  description = "Cognito user pool whose ID tokens the load balancer verifies."
}

variable "cognito_app_client_id" {
  type        = string
  description = "Cognito app client id expected in the aud claim."
}

variable "access_logs_bucket_parameter" {
  type        = string
  description = "SSM parameter that holds the shared access log bucket of the load balancers."
  default     = "/addons/org/elb-logs/bucket-name"
}

variable "access_logs_prefix" {
  type        = string
  description = "Prefix of the access logs: <repository>/<environment>."
}

variable "web_acl_arn" {
  type        = string
  description = "Regional web ACL of the account add-ons; null associates none."
  default     = null
}

variable "allow_internet_without_web_acl" {
  type        = bool
  description = "Accept the public load balancer without a web ACL."
  default     = false
}

variable "deletion_protection" {
  type        = bool
  description = "Deletion protection of the load balancer."
  default     = true
}
