# VPC, subnets, route tables, S3 and DynamoDB endpoints, NAT Elastic IP, default security group with no rules and the four workload
# security groups. The private default route and the NAT gateway belong to the NAT scheduler function, not to the state.
# No flow logs: prod only, and this path is dev only.
module "vpc" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/vpc?ref=v1.0.0"

  context        = var.context
  region_code    = var.region_code
  env_type       = var.env_type
  descriptor     = "ecs"
  cidr_block     = var.vpc_cidr
  create_nat_eip = true
}

data "aws_region" "current" {}

# Free gateway endpoint of the history table on the private table only, with the default endpoint policy: the task roles
# limit the actions and the table. The S3 endpoint comes from the vpc block.
resource "aws_vpc_endpoint" "dynamodb" {
  vpc_id            = module.vpc.vpc_id
  service_name      = "com.amazonaws.${data.aws_region.current.region}.dynamodb"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [module.vpc.private_route_table_id]

  tags = { Name = "vpce-${var.region_code}-${var.context}-ecs-dynamodb-${var.env_type}" }
}

module "sg_alb" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/security-group?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-alb"
  description = "Load balancer: HTTPS and HTTP from the internet, egress to the services and the token issuer"
  vpc_id      = module.vpc.vpc_id

  ingress_rules = {
    https = {
      description = "HTTPS from the internet to the load balancer"
      from_port   = 443
      to_port     = 443
      cidr_ipv4   = "0.0.0.0/0"
    }
    http = {
      description = "HTTP from the internet to the load balancer (only redirects to HTTPS)"
      from_port   = 80
      to_port     = 80
      cidr_ipv4   = "0.0.0.0/0"
    }
  }

  egress_rules = {
    jwks = {
      description = "Load balancer to the token issuer public keys (JWKS) over HTTPS"
      from_port   = 443
      to_port     = 443
      cidr_ipv4   = "0.0.0.0/0"
    }
    services = {
      description                  = "Load balancer to the services on the task port"
      from_port                    = var.task_port
      to_port                      = var.task_port
      referenced_security_group_id = module.sg_svc.security_group_id
    }
  }
}

module "sg_svc" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/security-group?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-svc"
  description = "Services: task port from the load balancer only, egress 443, database and cache"
  vpc_id      = module.vpc.vpc_id

  ingress_rules = {
    alb = {
      description                  = "Task port from the load balancer"
      from_port                    = var.task_port
      to_port                      = var.task_port
      referenced_security_group_id = module.sg_alb.security_group_id
    }
  }

  egress_rules = {
    https = {
      description = "HTTPS egress (registry, logs, secrets, topic through the NAT; S3 through the endpoint)"
      from_port   = 443
      to_port     = 443
      cidr_ipv4   = "0.0.0.0/0"
    }
    database = {
      description                  = "Services to the database"
      from_port                    = var.database_port
      to_port                      = var.database_port
      referenced_security_group_id = module.sg_db.security_group_id
    }
  }
}

module "sg_job" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/security-group?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-job"
  description = "Jobs (ingest, migration, rotation function): no ingress, egress 443 and database"
  vpc_id      = module.vpc.vpc_id

  egress_rules = {
    https = {
      description = "HTTPS egress (registry, logs, secrets, topic through the NAT; S3 through the endpoint)"
      from_port   = 443
      to_port     = 443
      cidr_ipv4   = "0.0.0.0/0"
    }
    database = {
      description                  = "Jobs to the database"
      from_port                    = var.database_port
      to_port                      = var.database_port
      referenced_security_group_id = module.sg_db.security_group_id
    }
  }
}

module "sg_db" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/security-group?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-db"
  description = "PostgreSQL: database port only from the services and jobs groups, no usable egress"
  vpc_id      = module.vpc.vpc_id

  ingress_rules = {
    services = {
      description                  = "PostgreSQL from the services"
      from_port                    = var.database_port
      to_port                      = var.database_port
      referenced_security_group_id = module.sg_svc.security_group_id
    }
    jobs = {
      description                  = "PostgreSQL from the jobs"
      from_port                    = var.database_port
      to_port                      = var.database_port
      referenced_security_group_id = module.sg_job.security_group_id
    }
  }
}
