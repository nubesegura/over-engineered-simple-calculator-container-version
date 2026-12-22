output "vpc_id" {
  description = "VPC id."
  value       = module.vpc.vpc_id
}

output "public_subnet_ids" {
  description = "Public subnet ids, zone a first."
  value       = module.vpc.public_subnet_ids
}

output "private_subnet_ids" {
  description = "Private subnet ids, zone a first."
  value       = module.vpc.private_subnet_ids
}

output "nat_public_subnet_id" {
  description = "Public subnet where the scheduler creates the NAT gateway (zone a)."
  value       = module.vpc.public_subnet_ids[0]
}

output "private_route_table_id" {
  description = "Private route table (the scheduler owns its default route)."
  value       = module.vpc.private_route_table_id
}

output "nat_eip_allocation_id" {
  description = "Allocation id of the NAT Elastic IP."
  value       = module.vpc.nat_eip_allocation_id
}

output "alb_security_group_id" {
  description = "Load balancer security group."
  value       = module.sg_alb.security_group_id
}

output "svc_security_group_id" {
  description = "Services security group."
  value       = module.sg_svc.security_group_id
}

output "job_security_group_id" {
  description = "Jobs security group (ingest, migration, rotation function)."
  value       = module.sg_job.security_group_id
}

output "db_security_group_id" {
  description = "Database security group."
  value       = module.sg_db.security_group_id
}
