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

output "db_name" {
  value = aws_db_instance.main.db_name
}

output "ingest_function_name" {
  value = aws_lambda_function.fn["ingest"].function_name
}

output "admin_function_name" {
  value = aws_lambda_function.fn["admin"].function_name
}

output "ingest_event_source_mapping_uuid" {
  value = aws_lambda_event_source_mapping.ingest.uuid
}

output "raw_bucket" {
  value = aws_s3_bucket.raw.bucket
}