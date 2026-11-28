# ---- DynamoDB: latest value per sensor --------------------------------

resource "aws_dynamodb_table" "latest" {
  name         = "${local.name}-latest"
  billing_mode = "PAY_PER_REQUEST" # pay per read/write, nothing when idle
  hash_key     = "sensor_id"       # one item per sensor

  attribute {
    name = "sensor_id"
    type = "S"
  }
  attribute {
    name = "site"
    type = "S"
  }

  # A second way to look things up: "all sensors at plant-01".
  global_secondary_index {
    name            = "site-index"
    hash_key        = "site"
    range_key       = "sensor_id"
    projection_type = "ALL"
  }

  server_side_encryption {
    enabled = true
  }
  point_in_time_recovery {
    enabled = true
  }
}

# ---- RDS Postgres: full history ---------------------------------------

resource "random_password" "db_master" {
  length           = 32
  special          = true
  override_special = "!#$%^&*()-_=+[]{}:?" # RDS rejects / @ " and spaces
}

resource "aws_db_subnet_group" "main" {
  name       = local.name
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_db_parameter_group" "postgres" {
  name   = "${local.name}-pg16"
  family = "postgres16"
  parameter {
    name  = "rds.force_ssl" # refuse unencrypted connections
    value = "1"
  }
}

resource "aws_db_instance" "main" {
  identifier        = local.name
  engine            = "postgres"
  engine_version    = "16"
  instance_class    = "db.t4g.micro" # Free Tier eligible
  allocated_storage = 20             # GB, Free Tier eligible
  storage_type      = "gp2"
  storage_encrypted = true

  db_name  = "plantpulse"
  username = "plantpulse_admin"
  password = random_password.db_master.result

  iam_database_authentication_enabled = true # lets Lambdas log in with IAM instead of a password
  db_subnet_group_name                = aws_db_subnet_group.main.name
  parameter_group_name                = aws_db_parameter_group.postgres.name
  vpc_security_group_ids              = [aws_security_group.rds.id]
  publicly_accessible                 = false
  multi_az                            = false
  backup_retention_period             = 1
  apply_immediately                   = true

  # Dev-only settings, so destroy is quick and clean:
  skip_final_snapshot = true
  deletion_protection = false
}