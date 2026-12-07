#!/usr/bin/env bash
# Report 11 — Fila SQS proto2-media-jobs e a DLQ proto2-media-jobs-dlq.
# Issue #80 · ARQUITETURA.md §8.12 · docs/aws/report_11_sqs.md
#
# Como rodar (AWS CloudShell, na raiz do repositório):
#   export OWNER=SeuNome
#   bash infra/scripts/11_sqs.sh
#
# Script linear (ARQUITETURA.md §10.5): recria as filas numa conta limpa.
# As URLs e os ARNs vão para infra/.state/outputs.env (SQS_QUEUE_URL é a mesma
# variável que a API e o worker leem). Se as filas já existirem (por exemplo,
# criadas pelo console), o script para sem alterar nada.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PROJECT=proto2
# shellcheck source=infra/scripts/00_env.sh
source "${SCRIPT_DIR}/00_env.sh"
# shellcheck source=infra/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

QUEUE_NAME="${PROJECT}-media-jobs"
DLQ_NAME="${PROJECT}-media-jobs-dlq"

# Valores da ARQUITETURA.md §8.12 (os mesmos do infra/dev/elasticmq.conf e do worker)
VISIBILITY_TIMEOUT=1800       # 30 min: acima da pior transcodificação; o heartbeat estende a cada 10 min
RECEIVE_WAIT_SECONDS=20       # long polling: menos chamadas vazias (e menos custo)
QUEUE_RETENTION=345600        # 4 dias
DLQ_RETENTION=1209600         # 14 dias, o máximo: tempo para analisar o que falhou
MAX_RECEIVE_COUNT=3           # no 3º recebimento sem sucesso a mensagem vai para a DLQ

require_env

# Proteção contra execução dupla: create-queue com o mesmo nome e atributos
# diferentes falha, e com os mesmos atributos apenas devolve a fila existente.
# Nos dois casos o resultado seria confuso; melhor parar.
for name in "${DLQ_NAME}" "${QUEUE_NAME}"; do
  if aws sqs get-queue-url --queue-name "${name}" >/dev/null 2>&1; then
    fail "A fila ${name} já existe em ${AWS_REGION}. Apague-a antes de rodar de novo (report 11, seção 11)."
  fi
done

printf 'Região: %s · Owner: %s\n' "${AWS_REGION}" "${OWNER}"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT
TAGS="Project=${PROJECT},Owner=${OWNER}"

queue_arn() {
  aws sqs get-queue-attributes --queue-url "$1" \
    --attribute-names QueueArn --query 'Attributes.QueueArn' --output text
}

# ---------------------------------------------------------------------------
# 1. DLQ primeiro: a fila principal aponta para o ARN dela no redrive
# ---------------------------------------------------------------------------
log "1/3 Criando a DLQ ${DLQ_NAME}"
cat > "${TMP_DIR}/dlq-attributes.json" <<EOF
{
  "MessageRetentionPeriod": "${DLQ_RETENTION}",
  "SqsManagedSseEnabled": "true"
}
EOF
DLQ_URL="$(aws sqs create-queue \
  --queue-name "${DLQ_NAME}" \
  --attributes "file://${TMP_DIR}/dlq-attributes.json" \
  --tags "${TAGS}" \
  --query QueueUrl --output text)"
DLQ_ARN="$(queue_arn "${DLQ_URL}")"
save_output SQS_DLQ_URL "${DLQ_URL}"
save_output SQS_DLQ_ARN "${DLQ_ARN}"

# ---------------------------------------------------------------------------
# 2. Fila principal, com redrive para a DLQ
#    RedrivePolicy é um JSON dentro de uma string; por isso o arquivo.
# ---------------------------------------------------------------------------
log "2/3 Criando a fila ${QUEUE_NAME}"
cat > "${TMP_DIR}/queue-attributes.json" <<EOF
{
  "VisibilityTimeout": "${VISIBILITY_TIMEOUT}",
  "ReceiveMessageWaitTimeSeconds": "${RECEIVE_WAIT_SECONDS}",
  "MessageRetentionPeriod": "${QUEUE_RETENTION}",
  "SqsManagedSseEnabled": "true",
  "RedrivePolicy": "{\\"deadLetterTargetArn\\":\\"${DLQ_ARN}\\",\\"maxReceiveCount\\":\\"${MAX_RECEIVE_COUNT}\\"}"
}
EOF
QUEUE_URL="$(aws sqs create-queue \
  --queue-name "${QUEUE_NAME}" \
  --attributes "file://${TMP_DIR}/queue-attributes.json" \
  --tags "${TAGS}" \
  --query QueueUrl --output text)"
QUEUE_ARN="$(queue_arn "${QUEUE_URL}")"
save_output SQS_QUEUE_URL "${QUEUE_URL}"
save_output SQS_QUEUE_ARN "${QUEUE_ARN}"

# ---------------------------------------------------------------------------
# 3. Conferência
# ---------------------------------------------------------------------------
log "3/3 Conferindo as filas"
for url in "${QUEUE_URL}" "${DLQ_URL}"; do
  aws sqs get-queue-attributes --queue-url "${url}" --attribute-names All --output table
  aws sqs list-queue-tags --queue-url "${url}" --output table
done

printf '\nPronto. Fila: %s\nDLQ:  %s\n' "${QUEUE_URL}" "${DLQ_URL}"
