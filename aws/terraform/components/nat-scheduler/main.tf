# NAT scheduler: the function (outside the VPC) with its role, log group and errors alarm, and the two schedules. The NAT
# gateway and the private default route are created by the function at run time, never by Terraform. The package is
# built and uploaded before the plan; only its location and hash come in.
data "aws_default_tags" "current" {}

module "schedules" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/nat-scheduler?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs"

  function_arn              = module.function.function_arn
  off_schedule              = var.off_schedule
  on_schedule               = var.on_schedule
  time_zone                 = var.time_zone
  enabled                   = var.schedule_enabled
  dead_letter_queue_arn     = var.dead_letter_queue_arn
  kms_key_arn               = var.kms_key_arn
  permissions_boundary_name = var.permissions_boundary_name
  public_subnet_id          = var.public_subnet_id
  eip_allocation_id         = var.eip_allocation_id
  private_route_table_id    = var.private_route_table_id
  nat_gateway_tags          = data.aws_default_tags.current.tags
}

module "function" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/lambda-function?ref=v1.0.0"

  context          = var.context
  region_code      = var.region_code
  env_type         = var.env_type
  service          = "ecs-nat-scheduler"
  role_name_suffix = "fnc"

  runtime      = "python3.14"
  architecture = "arm64"
  handler      = "handler.handler"
  memory_mb    = 128
  timeout_s    = 300
  artifact     = var.artifact
  create_alias = false
  tracing      = false # X-Ray is prod only and this path is dev only.

  log_retention_days        = var.log_retention_days
  permissions_boundary_name = var.permissions_boundary_name
  trust_source_account      = true
  statements                = module.schedules.function_statements
  dead_letter               = { queue_arn = var.dead_letter_queue_arn, kms_key_arn = var.kms_key_arn }

  environment = {
    PUBLIC_SUBNET_ID       = var.public_subnet_id
    PRIVATE_ROUTE_TABLE_ID = var.private_route_table_id
    EIP_ALLOCATION_ID      = var.eip_allocation_id
    NAME_TAG               = module.schedules.nat_gateway_name
    TAGS_JSON              = jsonencode(data.aws_default_tags.current.tags)
  }

  alarm_topic_arn = var.alert_topic_arn
  alarms = {
    errors = {
      period              = 300
      threshold           = 1
      comparison_operator = "GreaterThanOrEqualToThreshold"
      description         = "The NAT scheduler function failed; the NAT gateway and the private default route may be inconsistent"
    }
  }
}
