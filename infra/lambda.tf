locals {
  lambda_zip = "${path.module}/../build/lambda.zip"

  lambda_common_env = {
    DB_HOST      = aws_db_instance.main.address
    DB_PORT      = tostring(aws_db_instance.main.port)
    DB_NAME      = aws_db_instance.main.db_name
    DB_APP_USER  = local.db_app_user
    LATEST_TABLE = aws_dynamodb_table.latest.name
    LOG_LEVEL    = "INFO"
  }

  # One entry per Lambda. Phases 8 and 9 add "query" and "replay" here.
  functions = {
    ingest = { handler = "plantpulse.handlers.ingest.handler", timeout = 60, memory = 256 }
    admin  = { handler = "plantpulse.handlers.admin.handler", timeout = 60, memory = 256 }
  }

  # Only the admin function gets the master password. It's kept out of
  # local.functions because Terraform won't loop over secret values.
  admin_env = {
    DB_ADMIN_USER     = aws_db_instance.main.username
    DB_ADMIN_PASSWORD = random_password.db_master.result
    ALLOW_TRUNCATE    = "true"
  }
}

resource "aws_cloudwatch_log_group" "lambda" {
  for_each          = local.functions
  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 14
}

resource "aws_lambda_function" "fn" {
  for_each = local.functions

  function_name    = "${local.name}-${each.key}"
  role             = aws_iam_role.lambda[each.key].arn
  handler          = each.value.handler
  runtime          = "python3.12"
  architectures    = ["arm64"] # Graviton: cheaper per second
  filename         = local.lambda_zip
  source_code_hash = filebase64sha256(local.lambda_zip) # redeploy only when the zip changes
  timeout          = each.value.timeout
  memory_size      = each.value.memory

  vpc_config {
    subnet_ids         = aws_subnet.private[*].id
    security_group_ids = [aws_security_group.lambda.id]
  }

  environment {
    variables = merge(local.lambda_common_env, each.key == "admin" ? local.admin_env : {})
  }

  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy_attachment.lambda_vpc]
}

# Where batches go after every retry has failed
resource "aws_sqs_queue" "ingest_dlq" {
  name                      = "${local.name}-ingest-dlq"
  message_retention_seconds = 1209600 # 14 days
  sqs_managed_sse_enabled   = true
}

# The link that makes Kinesis call the ingest Lambda
resource "aws_lambda_event_source_mapping" "ingest" {
  event_source_arn                   = aws_kinesis_stream.telemetry.arn
  function_name                      = aws_lambda_function.fn["ingest"].arn
  starting_position                  = "TRIM_HORIZON" # start from the oldest message kept
  batch_size                         = 500
  maximum_batching_window_in_seconds = 5    # wait up to 5 s to fill a batch
  bisect_batch_on_function_error     = true # on error, split the batch to find the bad part
  maximum_retry_attempts             = 10
  maximum_record_age_in_seconds      = -1

  destination_config {
    on_failure {
      destination_arn = aws_sqs_queue.ingest_dlq.arn
    }
  }

  depends_on = [aws_iam_role_policy.ingest]
}