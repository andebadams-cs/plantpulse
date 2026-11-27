output "aws_region" {
  value = local.region
}

output "iot_endpoint" {
  value = data.aws_iot_endpoint.data.endpoint_address
}

output "simulator_client_id_prefix" {
  value = "${local.name}-sim-"
}

output "kinesis_stream_name" {
  value = aws_kinesis_stream.telemetry.name
}

output "simulator_certificate_pem" {
  value     = aws_iot_certificate.simulator.certificate_pem
  sensitive = true
}

output "simulator_private_key" {
  value     = aws_iot_certificate.simulator.private_key
  sensitive = true
}