# History table of the dynamodb data store with its own customer managed key. Kept by an idle destroy of the
# environment: it depends on no other unit, and its key is not the environment key.
module "kms" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/kms-key?ref=v1.0.0"

  context          = var.context
  region_code      = var.region_code
  env_type         = var.env_type
  alias_descriptor = "ecs-history"
  name_tag         = true
  policy_id        = "kms-${var.region_code}-${var.context}-ecs-history-${var.env_type}"
  description      = "CMK of the ${var.context} ecs history table (${var.env_type})"

  deletion_window_days       = 30
  restrict_to_caller_account = true
  via_services               = ["dynamodb"]
  service_producers          = ["dynamodb.amazonaws.com"]
}

# One on-demand table: history rows and id markers share it. The throttle alarms live in the alarms unit, so that this
# unit does not depend on the alerts topic.
module "table" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/dynamodb-table?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-history"

  hash_key  = "pk"
  range_key = "sk"
  attributes = [
    { name = "pk", type = "S" },
    { name = "sk", type = "S" },
  ]

  kms_key_arn            = module.kms.key_arn
  point_in_time_recovery = true
  deletion_protection    = true
  contributor_insights   = false
  throttle_alarms        = false
}
