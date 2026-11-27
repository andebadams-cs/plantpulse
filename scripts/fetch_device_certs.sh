#!/usr/bin/env bash
# Write the simulator's certificate and key from Terraform into ./certs (git-ignored).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$ROOT/certs"
umask 077   # new files readable only by you
terraform -chdir="$ROOT/infra" output -raw simulator_certificate_pem > "$ROOT/certs/device.pem.crt"
terraform -chdir="$ROOT/infra" output -raw simulator_private_key     > "$ROOT/certs/private.pem.key"
curl -fsSL https://www.amazontrust.com/repository/AmazonRootCA1.pem -o "$ROOT/certs/AmazonRootCA1.pem"
echo "certs written to $ROOT/certs"