#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
POLICY_DIR="${REPO_ROOT}/infra/policies"

export PROJECT=proto2
# shellcheck source=infra/scripts/00_env.sh
source "${SCRIPT_DIR}/00_env.sh"
# shellcheck source=infra/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

SUFIXO="${SUFIXO:-}"
CLOUDFRONT_ORIGIN="${CLOUDFRONT_ORIGIN:-}"

[ -n "${SUFIXO}" ] || fail "Defina SUFIXO, por exemplo: SUFIXO=grupob31641132."
case "${SUFIXO}" in
  *[!a-z0-9-]*|-*|*-)
    fail "SUFIXO deve conter somente letras minúsculas, números e hífens, sem hífen nas pontas."
    ;;
esac

BUCKET="proto2-media-${SUFIXO}"
[ "${#BUCKET}" -le 63 ] || fail "O nome do bucket excede 63 caracteres."

if [ -n "${CLOUDFRONT_ORIGIN}" ]; then
  [[ "${CLOUDFRONT_ORIGIN}" =~ ^https://[a-z0-9-]+\.cloudfront\.net$ ]] \
    || fail "CLOUDFRONT_ORIGIN deve ser uma origem https://<distribuição>.cloudfront.net."
fi

[ -f "${POLICY_DIR}/media-bucket-lifecycle.json" ] \
  || fail "Policy de lifecycle não encontrada em ${POLICY_DIR}/media-bucket-lifecycle.json."

require_env

SOURCE_BUCKET="proto1-avatars-${SUFIXO}"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT
CORS_CONFIG="${TMP_DIR}/media-bucket-cors.json"

if aws s3api head-bucket --bucket "${BUCKET}" 2>/dev/null; then
  BUCKET_LOCATION="$(aws s3api get-bucket-location \
    --bucket "${BUCKET}" \
    --query LocationConstraint \
    --output text)"
  [ "${BUCKET_LOCATION}" = "None" ] && BUCKET_LOCATION="us-east-1"
  [ "${BUCKET_LOCATION}" = "${AWS_REGION}" ] || fail \
    "O bucket já existe em ${BUCKET_LOCATION}, mas AWS_REGION está em ${AWS_REGION}."
  printf 'Bucket existente encontrado; configurações serão reforçadas.\n'
else
  if [ "${AWS_REGION}" = "us-east-1" ]; then
    aws s3api create-bucket \
      --bucket "${BUCKET}" \
      --region "${AWS_REGION}"
  else
    aws s3api create-bucket \
      --bucket "${BUCKET}" \
      --region "${AWS_REGION}" \
      --create-bucket-configuration "LocationConstraint=${AWS_REGION}"
  fi
fi

aws s3api put-public-access-block \
  --bucket "${BUCKET}" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

aws s3api put-bucket-ownership-controls \
  --bucket "${BUCKET}" \
  --ownership-controls Rules="[{ObjectOwnership=BucketOwnerEnforced}]"

aws s3api put-bucket-encryption \
  --bucket "${BUCKET}" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

aws s3api put-bucket-tagging \
  --bucket "${BUCKET}" \
  --tagging "TagSet=[{Key=Project,Value=proto2},{Key=Owner,Value=${OWNER}}]"

# Antes da CloudFront (#84) o CORS aceita só o frontend local. Com a CloudFront, só ela:
# em produção nenhuma outra origem envia ao bucket, e o dev usa o storage local (ARQ §12).
ALLOWED_ORIGIN="http://localhost:5173"
if [ -n "${CLOUDFRONT_ORIGIN}" ]; then
  ALLOWED_ORIGIN="${CLOUDFRONT_ORIGIN}"
fi
cat > "${CORS_CONFIG}" <<EOF
{
  "CORSRules": [
    {
      "AllowedOrigins": ["${ALLOWED_ORIGIN}"],
      "AllowedMethods": ["POST", "GET", "HEAD"],
      "AllowedHeaders": ["*"],
      "ExposeHeaders": ["ETag"],
      "MaxAgeSeconds": 3000
    }
  ]
}
EOF

aws s3api put-bucket-cors \
  --bucket "${BUCKET}" \
  --cors-configuration "file://${CORS_CONFIG}"

aws s3api put-bucket-lifecycle-configuration \
  --bucket "${BUCKET}" \
  --lifecycle-configuration "file://${POLICY_DIR}/media-bucket-lifecycle.json"

VERSIONING_STATUS="$(aws s3api get-bucket-versioning \
  --bucket "${BUCKET}" \
  --query Status \
  --output text)"
case "${VERSIONING_STATUS}" in
  None|Suspended|"") ;;
  Enabled) fail "O versionamento está habilitado em ${BUCKET}; desative-o antes de continuar." ;;
  *) fail "Status de versionamento inesperado em ${BUCKET}: ${VERSIONING_STATUS}." ;;
esac

printf '\nCopiando avatares de s3://%s/avatars/ para s3://%s/avatars/ sem alterar a origem.\n' \
  "${SOURCE_BUCKET}" "${BUCKET}"
aws s3 sync \
  "s3://${SOURCE_BUCKET}/avatars/" \
  "s3://${BUCKET}/avatars/"

printf '\nVerificação do bucket %s:\n' "${BUCKET}"
aws s3api get-public-access-block --bucket "${BUCKET}"
aws s3api get-bucket-ownership-controls --bucket "${BUCKET}"
aws s3api get-bucket-encryption --bucket "${BUCKET}"
aws s3api get-bucket-versioning --bucket "${BUCKET}"
aws s3api get-bucket-tagging --bucket "${BUCKET}"
aws s3api get-bucket-cors --bucket "${BUCKET}"
aws s3api get-bucket-lifecycle-configuration --bucket "${BUCKET}"

printf '\nPronto. Bucket privado: %s\n' "${BUCKET}"
