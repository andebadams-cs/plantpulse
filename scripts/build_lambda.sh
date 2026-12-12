#!/usr/bin/env bash
# Build build/lambda.zip: your code + its packages + the RDS certificate bundle.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build"
PKG="$BUILD/package"

rm -rf "$PKG" "$BUILD/lambda.zip"
mkdir -p "$PKG"

# Packages, installed into the build folder instead of your venv
python3 -m pip install --quiet --no-compile --target "$PKG" -r "$ROOT/requirements-lambda.txt"

# Your code
cp -R "$ROOT/src/plantpulse" "$PKG/"

# Amazon's certificate bundle, so TLS to RDS can be verified
mkdir -p "$PKG/plantpulse/certs"
curl -fsSL https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem \
  -o "$PKG/plantpulse/certs/rds-global-bundle.pem"

# Remove clutter, then fix every file's date and sort the file list.
# Same code -> byte-identical zip -> Terraform doesn't redeploy for no reason.
find "$PKG" -type d \( -name __pycache__  -o -name tests \) -prune -exec rm -rf {} +
find "$PKG" -exec touch -t 202001010000 {} +
(cd "$PKG" && find . -type f | LC_ALL=C sort | zip -q -X -9 "$BUILD/lambda.zip" -@)

echo "built $BUILD/lambda.zip"