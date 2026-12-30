# Ingestion bucket, the only bucket of this repository: private, versioned, encrypted with the environment key, TLS only,
# object events to EventBridge (the ingest rule filters incoming/*.csv).
data "aws_partition" "current" {}

data "aws_caller_identity" "current" {}

locals {
  account_arn = "arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}"
  macie_role  = "${local.account_arn}:role/aws-service-role/macie.amazonaws.com/AWSServiceRoleForAmazonMacie"

  # Objects under these prefixes expire. incoming/ objects are moved by the ingest task, so only old versions are cleaned.
  expiring_prefixes = {
    processed = var.processed_retention_days
    rejected  = var.rejected_retention_days
    reports   = var.reports_retention_days
  }
}

module "ingest_bucket" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/s3-bucket?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-ingest"
  kms_key_arn = var.kms_key_arn

  force_destroy             = var.force_destroy
  eventbridge_notifications = true

  lifecycle_rules = concat(
    [for name, days in local.expiring_prefixes : {
      id                                     = "expire-${name}"
      prefix                                 = "${name}/"
      expiration_days                        = days
      noncurrent_version_expiration_days     = var.noncurrent_retention_days
      abort_incomplete_multipart_upload_days = 7
    }],
    [{
      id                                     = "expire-noncurrent-versions"
      noncurrent_version_expiration_days     = var.noncurrent_retention_days
      abort_incomplete_multipart_upload_days = 7
    }],
  )

  # Explicit allow for the Macie service-linked role, matched through aws:PrincipalArn under the account principal so
  # that the policy is accepted whether or not Macie is enabled in the account.
  policy_statements = [{
    sid        = "AllowMacieServiceLinkedRole"
    principals = { AWS = ["${local.account_arn}:root"] }
    actions    = ["s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation"]
    condition  = { ArnEquals = { "aws:PrincipalArn" = [local.macie_role] } }
  }]
}
