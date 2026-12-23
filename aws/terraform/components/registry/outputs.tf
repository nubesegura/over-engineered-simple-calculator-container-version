output "repository_urls" {
  description = "Repository URL by image (add, sub, mul, div, history, ingest, migrate)."
  value       = { for k, r in module.repository : k => r.repository_url }
}

output "repository_arns" {
  description = "Repository ARN by image."
  value       = { for k, r in module.repository : k => r.repository_arn }
}

output "repository_names" {
  description = "Repository name by image."
  value       = { for k, r in module.repository : k => r.repository_name }
}
