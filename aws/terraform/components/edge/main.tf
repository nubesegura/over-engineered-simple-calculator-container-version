# Load balancer, HTTPS listener (default answer 404) and HTTP redirect, one HTTPS target group per service, one
# preflight and one token rule per service, and the two parameters that publish the alias target of the API.
data "aws_region" "current" {}

# Published by the shared-resources repository (certificate) and the account add-ons (access log bucket). Both
# values hold the account id: `value` is sensitive, so plans do not print them.
data "aws_ssm_parameter" "certificate" {
  name = "/${var.context}/${var.env_type}/api-certificate-arn"
}

data "aws_ssm_parameter" "access_logs_bucket" {
  name = var.access_logs_bucket_parameter
}

locals {
  # Order fixes the rule priorities: preflight 10-50, always before token 110-150.
  services = ["add", "sub", "mul", "div", "history"]
  paths    = { for s in local.services : s => ["/api/v1/${s}", "/api/ecs/v1/${s}"] }
  issuer   = "https://cognito-idp.${data.aws_region.current.region}.amazonaws.com/${var.cognito_user_pool_id}"

  token = {
    issuer        = local.issuer
    jwks_endpoint = "${local.issuer}/.well-known/jwks.json"
    claims = [
      { name = "aud", values = [var.cognito_app_client_id] },
      { name = "token_use", values = ["id"] },
    ]
  }

  preflight_rules = {
    for i, s in local.services : "preflight-${s}" => {
      priority      = (i + 1) * 10
      paths         = local.paths[s]
      methods       = ["OPTIONS"]
      target_group  = s
      without_token = true
      token         = null
    }
  }
  token_rules = {
    for i, s in local.services : "token-${s}" => {
      priority      = 100 + (i + 1) * 10
      paths         = local.paths[s]
      methods       = []
      target_group  = s
      without_token = false
      token         = local.token
    }
  }
}

module "alb" {
  source = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/alb?ref=v1.0.0"

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-api"

  vpc_id             = var.vpc_id
  subnet_ids         = var.public_subnet_ids
  security_group_ids = [var.alb_security_group_id]
  certificate_arn    = data.aws_ssm_parameter.certificate.value

  internet_facing                = true
  web_acl_arn                    = var.web_acl_arn
  allow_internet_without_web_acl = var.allow_internet_without_web_acl
  deletion_protection            = var.deletion_protection
  http_redirect                  = true

  access_logs_bucket = data.aws_ssm_parameter.access_logs_bucket.value
  access_logs_prefix = var.access_logs_prefix

  target_groups = {
    for s in local.services : s => {
      # "history" does not fit in the 32 characters of a target group name.
      descriptor  = "ecs-${s == "history" ? "hist" : s}"
      target_type = "ip"
      port        = var.task_port
      health_check = {
        path = "/health"
      }
    }
  }

  rules = merge(local.preflight_rules, local.token_rules)
}

# Contract with shared-resources: names, type and values equal on every deploy path.
resource "aws_ssm_parameter" "dns_name" {
  name        = "/${var.context}/${var.env_type}/api-backends/ecs/dns-name"
  type        = "String"
  tier        = "Standard"
  description = "DNS name of the container backend load balancer"
  value       = module.alb.dns_name
}

resource "aws_ssm_parameter" "hosted_zone_id" {
  name        = "/${var.context}/${var.env_type}/api-backends/ecs/hosted-zone-id"
  type        = "String"
  tier        = "Standard"
  description = "Canonical hosted zone id of the container backend load balancer"
  value       = module.alb.zone_id
}
