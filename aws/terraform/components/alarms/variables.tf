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

variable "alert_topic_arn" {
  type        = string
  description = "Alerts topic, the action of every alarm."
}

variable "cluster_name" {
  type        = string
  description = "Name of the ECS cluster."
}

variable "service_names" {
  type        = map(string)
  description = "Service name by service (add, sub, mul, div, history)."
}

variable "target_group_arns" {
  type        = map(string)
  description = "Target group ARN by service."
}

variable "listener_arn" {
  type        = string
  description = "ARN of the HTTPS listener of the load balancer."
}

variable "ingest_rule_arn" {
  type        = string
  description = "ARN of the ingest rule."
}

variable "service_cpu_percent" {
  type        = number
  description = "Average CPU percent of a service that raises its alarm."
}

variable "service_memory_percent" {
  type        = number
  description = "Average memory percent of a service that raises its alarm."
}

variable "alb_5xx_count" {
  type        = number
  description = "Load balancer 5XX responses in 5 minutes that raise the alarm."
}

variable "target_5xx_count" {
  type        = number
  description = "Target 5XX responses in 5 minutes above which the alarm is raised."
}

variable "history_table_name" {
  type        = string
  description = "Name of the history table (throttle alarms)."
}

variable "mute_schedule" {
  type        = string
  description = "Cron expression (five fields) that starts the night mute of the alarm actions."
}

variable "mute_duration" {
  type        = string
  description = "Length of the night mute (ISO 8601 duration)."
}

variable "time_zone" {
  type        = string
  description = "Time zone of the mute schedule."
}
