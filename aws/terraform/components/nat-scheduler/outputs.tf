output "function_name" {
  description = "Name of the NAT scheduler function (invoked with on before anything that needs egress)."
  value       = module.function.function_name
}
