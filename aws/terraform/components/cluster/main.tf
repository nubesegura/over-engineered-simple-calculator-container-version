# ECS cluster. It needs no data store unit: the migration task lives in db-rotation.
module "cluster" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/ecs-cluster?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs"

  container_insights = var.enable_container_insights ? "enabled" : "disabled"
}
