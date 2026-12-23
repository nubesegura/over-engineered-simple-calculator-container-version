output "target_group_arns" {
  description = "Target group ARN by service (add, sub, mul, div, history)."
  value       = module.alb.target_group_arns
}

output "listener_arn" {
  description = "ARN of the HTTPS listener."
  value       = module.alb.https_listener_arn
}

output "dns_name" {
  description = "DNS name of the load balancer."
  value       = module.alb.dns_name
}

output "zone_id" {
  description = "Canonical hosted zone id of the load balancer."
  value       = module.alb.zone_id
}
