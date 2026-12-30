# Redis OSS read cache of the calculator results (derived data only): its security group (Redis port from the services
# group only, no egress), the matching egress rule on the services group and the replication group with encryption at
# rest (service key) and in transit.
module "sg_cache" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/security-group?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-cache"
  description = "Cache: Redis port only from the services group, no usable egress"
  vpc_id      = var.vpc_id

  ingress_rules = {
    services = {
      description                  = "Redis from the services group"
      from_port                    = var.cache_port
      to_port                      = var.cache_port
      referenced_security_group_id = var.svc_security_group_id
    }
  }
}

# The services group belongs to the network unit; its rules are separate resources, so this one does not show there.
resource "aws_vpc_security_group_egress_rule" "services_to_cache" {
  security_group_id            = var.svc_security_group_id
  description                  = "Services to the cache"
  ip_protocol                  = "tcp"
  from_port                    = var.cache_port
  to_port                      = var.cache_port
  referenced_security_group_id = module.sg_cache.security_group_id
}

module "cache" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/elasticache-redis?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs"

  subnet_ids         = var.subnet_ids
  security_group_ids = [module.sg_cache.security_group_id]

  engine_version          = var.engine_version
  node_type               = var.node_type
  cache_node_count        = var.cache_node_count
  port                    = var.cache_port
  use_service_managed_key = true
  snapshot_retention_days = var.snapshot_retention_days
  apply_immediately       = var.apply_immediately
}
