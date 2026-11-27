# ---- Kinesis: the conveyor belt ---------------------------------------

resource "aws_kinesis_stream" "telemetry" {
  name             = "${local.name}-telemetry"
  shard_count      = 1  # 1 shard handles 1,000 records/second, plenty for 500 sensors
  retention_period = 24 # hours to keep each message
  encryption_type  = "KMS"
  kms_key_id       = "alias/aws/kinesis"

  stream_mode_details {
    stream_mode = "PROVISIONED"
  }
}

# ---- IoT Core: the device's identity -----------------------------------

# The address devices connect to.
data "aws_iot_endpoint" "data" {
  endpoint_type = "iot:Data-ATS"
}

# A "thing" is IoT Core's record of one device (here, the simulator).
resource "aws_iot_thing" "simulator" {
  name = "${local.name}-simulator"
}

# The device's certificate and private key (its ID card).
resource "aws_iot_certificate" "simulator" {
  active = true
}

# What this certificate is allowed to do: connect with our client IDs,
# and publish only under plantpulse/dev/. Nothing else.
resource "aws_iot_policy" "simulator" {
  name = "${local.name}-simulator"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "iot:Connect"
        Resource = "arn:${local.partition}:iot:${local.region}:${local.account_id}:client/${local.name}-sim-*"
      },
      {
        Effect   = "Allow"
        Action   = "iot:Publish"
        Resource = "arn:${local.partition}:iot:${local.region}:${local.account_id}:topic/plantpulse/${var.environment}/*"
      }
    ]
  })
}

resource "aws_iot_policy_attachment" "simulator" {
  policy = aws_iot_policy.simulator.name
  target = aws_iot_certificate.simulator.arn
}

resource "aws_iot_thing_principal_attachment" "simulator" {
  thing     = aws_iot_thing.simulator.name
  principal = aws_iot_certificate.simulator.arn
}

# ---- The rule that forwards messages to Kinesis ---------------------------

# IoT Core needs permission to write to Kinesis. This role grants it.
resource "aws_iam_role" "iot_rule" {
  name = "${local.name}-iot-rule"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "iot.amazonaws.com" }
      Condition = { StringEquals = { "aws:SourceAccount" = local.account_id } }
    }]
  })
}

resource "aws_cloudwatch_log_group" "iot_errors" {
  name              = "/plantpulse/${var.environment}/iot-rule-errors"
  retention_in_days = 14
}

resource "aws_iam_role_policy" "iot_rule" {
  name = "iot-rule"
  role = aws_iam_role.iot_rule.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "kinesis:PutRecord", Resource = aws_kinesis_stream.telemetry.arn },
      {
        Effect    = "Allow", Action = "kms:GenerateDataKey", Resource = "*"
        Condition = { StringEquals = { "kms:ViaService" = "kinesis.${local.region}.amazonaws.com" } }
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
        Resource = "${aws_cloudwatch_log_group.iot_errors.arn}:*"
      }
    ]
  })
}

resource "aws_iot_topic_rule" "to_kinesis" {
  name        = replace("${local.name}_telemetry_to_kinesis", "-", "_") # rule names can't contain hyphens
  enabled     = true
  sql         = "SELECT * FROM 'plantpulse/${var.environment}/+/+/telemetry'"
  sql_version = "2016-03-23"

  kinesis {
    role_arn      = aws_iam_role.iot_rule.arn
    stream_name   = aws_kinesis_stream.telemetry.name
    partition_key = "$${topic(4)}" # the sensor_id part of the topic; $$ is NOT a typo
  }

  error_action {
    cloudwatch_logs {
      role_arn       = aws_iam_role.iot_rule.arn
      log_group_name = aws_cloudwatch_log_group.iot_errors.name
    }
  }
}