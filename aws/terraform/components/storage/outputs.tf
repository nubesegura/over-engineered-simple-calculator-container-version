output "ingest_bucket_name" {
  description = "Name of the ingestion bucket."
  value       = module.ingest_bucket.bucket_name
}

output "ingest_bucket_arn" {
  description = "ARN of the ingestion bucket."
  value       = module.ingest_bucket.bucket_arn
}
