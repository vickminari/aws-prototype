#!/usr/bin/env bash
# Report 12 — IAM roles e parâmetros /proto2/ (issue #81).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
POLICY_DIR="${REPO_ROOT}/infra/policies"

export PROJECT=proto2
# shellcheck source=infra/scripts/00_env.sh
source "${SCRIPT_DIR}/00_env.sh"
# shellcheck source=infra/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

APP_ROLE="proto2-app-role"
WORKER_ROLE="proto2-worker-role"
MANAGED_POLICIES=(
  "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
  "arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy"
)
PARAM_PREFIX="/proto2/prod"
ORIGIN_SECRET_PARAM="/proto2/infra/ORIGIN_VERIFY_SECRET"
SUFIXO="${SUFIXO:-}"
QUEUE_NAME="proto2-media-jobs"

require_env
[ -n "${SUFIXO}" ] || fail "Defina SUFIXO, por exemplo: SUFIXO=grupob31641132."
case "${SUFIXO}" in
  *[!a-z0-9-]*|-*|*-)
    fail "SUFIXO deve conter somente letras minúsculas, números e hífens, sem hífen nas pontas."
    ;;
esac
BUCKET_NAME="proto2-media-${SUFIXO}"
[ "${#BUCKET_NAME}" -le 63 ] || fail "O nome do bucket excede 63 caracteres."
aws s3api head-bucket --bucket "${BUCKET_NAME}" >/dev/null \
  || fail "Bucket ${BUCKET_NAME} não encontrado. Conclua o report 10 (#79) antes."
if [ -z "${SQS_QUEUE_URL:-}" ]; then
  SQS_QUEUE_URL="$(aws sqs get-queue-url \
    --queue-name "${QUEUE_NAME}" \
    --query QueueUrl \
    --output text)" || fail \
    "SQS_QUEUE_URL não encontrada. Crie ${QUEUE_NAME} antes."
fi
[ -n "${SQS_QUEUE_URL}" ] && [ "${SQS_QUEUE_URL}" != "None" ] || fail \
  "SQS_QUEUE_URL inválida. Crie ${QUEUE_NAME} antes."
if [ -z "${SQS_QUEUE_ARN:-}" ]; then
  SQS_QUEUE_ARN="$(aws sqs get-queue-attributes \
    --queue-url "${SQS_QUEUE_URL}" \
    --attribute-names QueueArn \
    --query 'Attributes.QueueArn' \
    --output text)" || fail "Não foi possível obter o ARN de ${QUEUE_NAME}."
fi
[ -n "${SQS_QUEUE_ARN}" ] && [ "${SQS_QUEUE_ARN}" != "None" ] || fail \
  "SQS_QUEUE_ARN inválida para ${QUEUE_NAME}."
case "${SQS_QUEUE_URL}" in
  */"${QUEUE_NAME}") ;;
  *) fail "SQS_QUEUE_URL não corresponde à fila ${QUEUE_NAME}." ;;
esac
case "${SQS_QUEUE_ARN}" in
  "arn:aws:sqs:${AWS_REGION}:"*":${QUEUE_NAME}") ;;
  *) fail "SQS_QUEUE_ARN não corresponde à fila ${QUEUE_NAME} na região ${AWS_REGION}." ;;
esac

for policy_file in \
  "${POLICY_DIR}/ec2-trust-policy.json" \
  "${POLICY_DIR}/app-role-policy.json" \
  "${POLICY_DIR}/worker-role-policy.json"; do
  [ -f "${policy_file}" ] || fail "Policy não encontrada: ${policy_file}."
done

CSRF_TRUSTED_ORIGINS="${CSRF_TRUSTED_ORIGINS:-}"
if [ -n "${CSRF_TRUSTED_ORIGINS}" ]; then
  case "${CSRF_TRUSTED_ORIGINS}" in
    https://?*) ;;
    *) fail "CSRF_TRUSTED_ORIGINS deve ser uma origem HTTPS da CloudFront." ;;
  esac
fi

log "1/4 Validando pré-requisitos e segredos de origem"
for source_name in DATABASE_URL JWT_SECRET CSRF_SECRET; do
  aws ssm get-parameter \
    --name "/proto1/prod/${source_name}" \
    --with-decryption \
    --query Parameter.Value \
    --output text >/dev/null \
    || fail "Não foi possível ler /proto1/prod/${source_name}."
done
if aws ssm get-parameter --name "${ORIGIN_SECRET_PARAM}" >/dev/null 2>&1; then
  ORIGIN_SECRET_EXISTS=true
else
  ORIGIN_SECRET_EXISTS=false
  command -v openssl >/dev/null 2>&1 || fail "openssl não encontrado."
fi
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
[ -n "${ACCOUNT_ID}" ] || fail "Não foi possível descobrir o Account ID."

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT
render_policy() {
  local source="$1" destination="$2"
  sed \
    -e "s/SUFIXO/${SUFIXO}/g" \
    -e "s/REGION/${AWS_REGION}/g" \
    -e "s/ACCOUNT_ID/${ACCOUNT_ID}/g" \
    "${source}" > "${destination}"
}
render_policy "${POLICY_DIR}/app-role-policy.json" "${TMP_DIR}/app-role-policy.json"
render_policy "${POLICY_DIR}/worker-role-policy.json" "${TMP_DIR}/worker-role-policy.json"

put_parameter() {
  local name="$1" value="$2" description="$3"
  if aws ssm get-parameter --name "${name}" >/dev/null 2>&1; then
    printf '    %s já existe e será preservado.\n' "${name}"
    return
  fi
  aws ssm put-parameter \
    --name "${name}" \
    --description "${description}" \
    --type SecureString \
    --value "${value}" \
    --tags "Key=Project,Value=proto2" "Key=Owner,Value=${OWNER}" \
    >/dev/null
}

log "2/4 Criando ou atualizando as roles da aplicação e do worker"
for role in "${APP_ROLE}" "${WORKER_ROLE}"; do
  if aws iam get-role --role-name "${role}" >/dev/null 2>&1; then
    printf '    Role existente: %s\n' "${role}"
  else
    aws iam create-role \
      --role-name "${role}" \
      --assume-role-policy-document "file://${POLICY_DIR}/ec2-trust-policy.json" \
      --tags Key=Project,Value=proto2 "Key=Owner,Value=${OWNER}" \
      >/dev/null
  fi
  aws iam update-assume-role-policy \
    --role-name "${role}" \
    --policy-document "file://${POLICY_DIR}/ec2-trust-policy.json"
  aws iam tag-role \
    --role-name "${role}" \
    --tags Key=Project,Value=proto2 "Key=Owner,Value=${OWNER}"
  for policy_arn in "${MANAGED_POLICIES[@]}"; do
    aws iam attach-role-policy --role-name "${role}" --policy-arn "${policy_arn}"
  done

  if [ "${role}" = "${APP_ROLE}" ]; then
    inline_policy="${TMP_DIR}/app-role-policy.json"
    inline_policy_name="proto2-app-policy"
  else
    inline_policy="${TMP_DIR}/worker-role-policy.json"
    inline_policy_name="proto2-worker-policy"
  fi
  aws iam put-role-policy \
    --role-name "${role}" \
    --policy-name "${inline_policy_name}" \
    --policy-document "file://${inline_policy}"

  if ! aws iam get-instance-profile \
    --instance-profile-name "${role}" >/dev/null 2>&1; then
    aws iam create-instance-profile \
      --instance-profile-name "${role}" \
      --tags Key=Project,Value=proto2 "Key=Owner,Value=${OWNER}" \
      >/dev/null
  fi
  if ! aws iam get-instance-profile \
    --instance-profile-name "${role}" \
    --query "InstanceProfile.Roles[?RoleName=='${role}'].RoleName" \
    --output text | grep -qx "${role}"; then
    aws iam add-role-to-instance-profile \
      --instance-profile-name "${role}" \
      --role-name "${role}"
  fi
  aws iam tag-instance-profile \
    --instance-profile-name "${role}" \
    --tags Key=Project,Value=proto2 "Key=Owner,Value=${OWNER}"
done

log "3/4 Copiando segredos e gravando a configuração da aplicação"
for name in DATABASE_URL JWT_SECRET CSRF_SECRET; do
  value="$(aws ssm get-parameter \
    --name "/proto1/prod/${name}" \
    --with-decryption \
    --query Parameter.Value \
    --output text)"
  put_parameter "${PARAM_PREFIX}/${name}" "${value}" \
    "proto2: valor migrado de /proto1/prod/${name}"
  unset value
done
put_parameter "${PARAM_PREFIX}/S3_BUCKET" "${BUCKET_NAME}" \
  "proto2: bucket S3 de mídia"
put_parameter "${PARAM_PREFIX}/STORAGE_BACKEND" "s3" \
  "proto2: backend de armazenamento"
put_parameter "${PARAM_PREFIX}/AWS_REGION" "${AWS_REGION}" \
  "proto2: região AWS da aplicação"
put_parameter "${PARAM_PREFIX}/LOG_LEVEL" "INFO" \
  "proto2: nível de log da aplicação"
put_parameter "${PARAM_PREFIX}/QUEUE_BACKEND" "sqs" \
  "proto2: backend da fila de processamento"
put_parameter "${PARAM_PREFIX}/SQS_QUEUE_URL" "${SQS_QUEUE_URL}" \
  "proto2: URL da fila de processamento"
put_parameter "${PARAM_PREFIX}/USER_QUOTA_BYTES" "104857600" \
  "proto2: cota de armazenamento por usuário"
if [ -n "${CSRF_TRUSTED_ORIGINS}" ]; then
  put_parameter "${PARAM_PREFIX}/CSRF_TRUSTED_ORIGINS" "${CSRF_TRUSTED_ORIGINS}" \
    "proto2: origem HTTPS confiável para CSRF"
fi

if [ "${ORIGIN_SECRET_EXISTS}" = true ]; then
  printf '    %s já existe e será preservado.\n' "${ORIGIN_SECRET_PARAM}"
else
  origin_secret="$(openssl rand -hex 32)"
  put_parameter "${ORIGIN_SECRET_PARAM}" "${origin_secret}" \
    "proto2: segredo de verificação da origem no ALB"
  unset origin_secret
fi

log "4/4 Verificando roles e parâmetros sem descriptografar valores"
for role in "${APP_ROLE}" "${WORKER_ROLE}"; do
  aws iam list-attached-role-policies --role-name "${role}" --output table
  aws iam get-instance-profile \
    --instance-profile-name "${role}" \
    --query 'InstanceProfile.Roles[].RoleName' \
    --output table
done
aws ssm get-parameters-by-path \
  --path "${PARAM_PREFIX}/" \
  --recursive \
  --query 'Parameters[].{Nome:Name,Tipo:Type,Versao:Version}' \
  --output table

printf '\nPronto. As roles proto2 e os parâmetros SSM foram configurados sem exibir valores.\n'
