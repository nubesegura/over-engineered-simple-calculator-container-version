# One repository per image: the six service images and the migration image, encrypted with the environment key.
locals {
  service_images = ["add", "sub", "mul", "div", "history", "ingest"]
  images_to_keep = merge({ for s in local.service_images : s => var.images_to_keep }, { migrate = var.migrate_images_to_keep })
}

module "repository" {
  source   = "git::https://github.com/nubesegura/nubesegura-terraform-modules.git//blocks/aws/ecr-repository?ref=v1.0.0"
  for_each = local.images_to_keep

  context     = var.context
  region_code = var.region_code
  env_type    = var.env_type
  descriptor  = "ecs-${each.key}"

  kms_key_arn    = var.kms_key_arn
  images_to_keep = each.value
  force_delete   = var.force_delete
}
