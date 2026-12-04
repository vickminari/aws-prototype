#!/usr/bin/env bash
# Report 13 — Security groups da sprint 2 e acesso ao RDS.
# Issue #82 · ARQUITETURA.md §8.4 · docs/aws/report_13_security_groups_proto2.md
#
# Como rodar (AWS CloudShell, na raiz do repositório):
#   export OWNER=SeuNome
#   bash infra/scripts/13_security_groups.sh
#
# Cria:
#   - proto2-sg-alb    (ALB, #83): entrada 80 só da CloudFront; saída 80 só para o proto2-sg-app
#   - proto2-sg-app    (ASG do app, #85): entrada 80 só do proto2-sg-alb
#   - proto2-sg-worker (ASG de workers, #86): nenhuma entrada
# Modifica:
#   - proto1-sg-db (RDS): entrada 5432 também do proto2-sg-app e do proto2-sg-worker,
#     e passa a ter Project=proto2 + PreviousProject=proto1 (ADR-019).
#
# Pré-requisitos: proto1-vpc (report 01) e proto1-sg-db (report 02). Os dois são
# buscados pelo nome, então o script não depende do infra/.state de quem os criou.
# Script linear (ARQUITETURA.md §10.5): recria os SGs da sprint 2 numa conta com a
# rede da sprint 1. Aborta se algum proto2-sg-* já existir.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PROJECT=proto2
# shellcheck source=infra/scripts/00_env.sh
source "${SCRIPT_DIR}/00_env.sh"
# shellcheck source=infra/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

require_env

# Recursos da sprint 1 reaproveitados: o nome continua proto1-* (ADR-019).
VPC_NAME="proto1-vpc"
SG_DB_NAME="proto1-sg-db"

SG_ALB_NAME="${PROJECT}-sg-alb"
SG_APP_NAME="${PROJECT}-sg-app"
SG_WORKER_NAME="${PROJECT}-sg-worker"

# Lista de IPs das bordas da CloudFront que falam com as origens, mantida pela AWS.
CF_PREFIX_LIST_NAME="com.amazonaws.global.cloudfront.origin-facing"

# ---------------------------------------------------------------------------
# 0. Recursos existentes: VPC, SG do banco e prefix list da CloudFront
# ---------------------------------------------------------------------------
log "0/6 Localizando a ${VPC_NAME}, o ${SG_DB_NAME} e a prefix list da CloudFront"
VPC_ID="$(aws ec2 describe-vpcs \
  --filters "Name=tag:Name,Values=${VPC_NAME}" \
  --query 'Vpcs[0].VpcId' --output text)"
[ "${VPC_ID}" != "None" ] || fail "${VPC_NAME} não encontrada (report 01)."
save_output VPC_ID "${VPC_ID}"

SG_DB_ID="$(aws ec2 describe-security-groups \
  --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=${SG_DB_NAME}" \
  --query 'SecurityGroups[0].GroupId' --output text)"
[ "${SG_DB_ID}" != "None" ] || fail "${SG_DB_NAME} não encontrado (report 02)."
save_output SG_DB_ID "${SG_DB_ID}"

CF_PREFIX_LIST_ID="$(aws ec2 describe-managed-prefix-lists \
  --filters "Name=prefix-list-name,Values=${CF_PREFIX_LIST_NAME}" \
  --query 'PrefixLists[0].PrefixListId' --output text)"
[ "${CF_PREFIX_LIST_ID}" != "None" ] || fail "Prefix list ${CF_PREFIX_LIST_NAME} não encontrada na região ${AWS_REGION}."
save_output CF_PREFIX_LIST_ID "${CF_PREFIX_LIST_ID}"

# A regra com esta prefix list pesa 55 na cota do SG (padrão: 60 regras de entrada
# por SG), segundo a documentação da CloudFront. Por isso o proto2-sg-alb não tem outra
# regra de entrada. Listas gerenciadas pela AWS não informam MaxEntries no
# describe-managed-prefix-lists; o script mostra só quantos blocos de IP a lista tem hoje.
CF_PREFIX_LIST_ENTRIES="$(aws ec2 get-managed-prefix-list-entries \
  --prefix-list-id "${CF_PREFIX_LIST_ID}" \
  --query 'length(Entries)' --output text)"
printf '    Prefix list %s: %s blocos de IP hoje (a regra pesa 55 na cota do SG)\n' \
  "${CF_PREFIX_LIST_ID}" "${CF_PREFIX_LIST_ENTRIES}"

# Proteção contra execução dupla: o nome do SG é único por VPC.
for name in "${SG_ALB_NAME}" "${SG_APP_NAME}" "${SG_WORKER_NAME}"; do
  existing="$(aws ec2 describe-security-groups \
    --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=${name}" \
    --query 'SecurityGroups[0].GroupId' --output text)"
  [ "${existing}" = "None" ] || fail "Já existe ${name} (${existing}). Veja a seção 11 do report 13 antes de rodar de novo."
done

printf 'Região: %s · VPC: %s · Owner: %s\n' "${AWS_REGION}" "${VPC_ID}" "${OWNER}"

# ---------------------------------------------------------------------------
# 1. Criação dos três SGs, ainda sem regras. As regras vêm depois porque o
#    proto2-sg-alb e o proto2-sg-app se referenciam (saída do ALB → app,
#    entrada do app ← ALB): os dois IDs precisam existir antes.
# ---------------------------------------------------------------------------
log "1/6 Criando ${SG_ALB_NAME}, ${SG_APP_NAME} e ${SG_WORKER_NAME}"
SG_ALB_ID="$(aws ec2 create-security-group \
  --group-name "${SG_ALB_NAME}" \
  --description "proto2 ALB: HTTP somente da CloudFront (prefix list)" \
  --vpc-id "${VPC_ID}" \
  --tag-specifications "$(tag_spec security-group "${SG_ALB_NAME}")" \
  --query 'GroupId' --output text)"
save_output SG_ALB_ID "${SG_ALB_ID}"

SG_APP_ID="$(aws ec2 create-security-group \
  --group-name "${SG_APP_NAME}" \
  --description "proto2 app (ASG): HTTP somente do proto2-sg-alb" \
  --vpc-id "${VPC_ID}" \
  --tag-specifications "$(tag_spec security-group "${SG_APP_NAME}")" \
  --query 'GroupId' --output text)"
save_output SG_APP_ID "${SG_APP_ID}"

SG_WORKER_ID="$(aws ec2 create-security-group \
  --group-name "${SG_WORKER_NAME}" \
  --description "proto2 worker (ASG): sem entrada, so conexoes de saida" \
  --vpc-id "${VPC_ID}" \
  --tag-specifications "$(tag_spec security-group "${SG_WORKER_NAME}")" \
  --query 'GroupId' --output text)"
save_output SG_WORKER_ID "${SG_WORKER_ID}"

# ---------------------------------------------------------------------------
# 2. proto2-sg-alb
#    Entrada: TCP 80 SOMENTE da prefix list da CloudFront. Um ALB aberto para
#    0.0.0.0/0 deixaria qualquer um contornar a CloudFront (e o HTTPS dela).
#    O SG sozinho ainda aceitaria a CloudFront de terceiros; o header secreto
#    X-Origin-Verify no listener (#83) garante que é a nossa distribuição.
#    Saída: a regra padrão (tudo para 0.0.0.0/0) é trocada por TCP 80 só para o
#    proto2-sg-app, o único destino que o ALB precisa alcançar (tráfego e health check).
# ---------------------------------------------------------------------------
log "2/6 Regras do ${SG_ALB_NAME}"
aws ec2 authorize-security-group-ingress \
  --group-id "${SG_ALB_ID}" \
  --ip-permissions "[
    {\"IpProtocol\": \"tcp\", \"FromPort\": 80, \"ToPort\": 80,
     \"PrefixListIds\": [{\"PrefixListId\": \"${CF_PREFIX_LIST_ID}\", \"Description\": \"HTTP somente das bordas da CloudFront\"}]}
  ]" >/dev/null
aws ec2 revoke-security-group-egress \
  --group-id "${SG_ALB_ID}" \
  --ip-permissions '[{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}]' >/dev/null
aws ec2 authorize-security-group-egress \
  --group-id "${SG_ALB_ID}" \
  --ip-permissions "[
    {\"IpProtocol\": \"tcp\", \"FromPort\": 80, \"ToPort\": 80,
     \"UserIdGroupPairs\": [{\"GroupId\": \"${SG_APP_ID}\", \"Description\": \"Encaminha para o Nginx das instancias (${SG_APP_NAME})\"}]}
  ]" >/dev/null

# ---------------------------------------------------------------------------
# 3. proto2-sg-app
#    Entrada: TCP 80 SOMENTE do proto2-sg-alb. As instâncias ficam em subnet
#    pública (ADR-026), mas nenhuma porta é aberta para a internet; sem porta 22
#    (Session Manager, ADR-004).
#    Saída: regra padrão mantida (GHCR, GitHub, SQS, SSM, CloudWatch, S3 pelo
#    endpoint e RDS).
# ---------------------------------------------------------------------------
log "3/6 Regras do ${SG_APP_NAME}"
aws ec2 authorize-security-group-ingress \
  --group-id "${SG_APP_ID}" \
  --ip-permissions "[
    {\"IpProtocol\": \"tcp\", \"FromPort\": 80, \"ToPort\": 80,
     \"UserIdGroupPairs\": [{\"GroupId\": \"${SG_ALB_ID}\", \"Description\": \"HTTP somente do ALB (${SG_ALB_NAME})\"}]}
  ]" >/dev/null

# ---------------------------------------------------------------------------
# 4. proto2-sg-worker
#    Nenhuma regra de entrada: o worker busca as mensagens na fila (pull, ADR-021)
#    e não recebe conexões. Saída padrão mantida (SQS, S3, RDS, GHCR, SSM,
#    CloudWatch). Como o SG é stateful, as respostas dessas conexões voltam sem
#    regra de entrada.
# ---------------------------------------------------------------------------
log "4/6 ${SG_WORKER_NAME}: sem regras de entrada (nada a fazer)"

# ---------------------------------------------------------------------------
# 5. proto1-sg-db (modificado na sprint 2)
#    Entrada 5432 também a partir do proto2-sg-app e do proto2-sg-worker (app e
#    worker gravam no mesmo RDS). A regra antiga, do proto1-sg-web, continua até o
#    cutover (#87). Retag: Project=proto2, PreviousProject=proto1, Owner=quem
#    modificou (ADR-019); o Name não muda.
# ---------------------------------------------------------------------------
log "5/6 Liberando o ${SG_DB_NAME} para o app e o worker da sprint 2"
aws ec2 authorize-security-group-ingress \
  --group-id "${SG_DB_ID}" \
  --ip-permissions "[
    {\"IpProtocol\": \"tcp\", \"FromPort\": 5432, \"ToPort\": 5432,
     \"UserIdGroupPairs\": [
       {\"GroupId\": \"${SG_APP_ID}\", \"Description\": \"PostgreSQL das instancias do app (${SG_APP_NAME})\"},
       {\"GroupId\": \"${SG_WORKER_ID}\", \"Description\": \"PostgreSQL dos workers (${SG_WORKER_NAME})\"}
     ]}
  ]" >/dev/null
retag_as_proto2 "${SG_DB_ID}"

# ---------------------------------------------------------------------------
# 6. Verificação: regras de entrada e saída e tags dos quatro SGs
#    (colar no report 13, seção 7)
# ---------------------------------------------------------------------------
log "6/6 Verificação"
aws ec2 describe-security-groups \
  --group-ids "${SG_ALB_ID}" "${SG_APP_ID}" "${SG_WORKER_ID}" "${SG_DB_ID}" \
  --query 'SecurityGroups[].{Nome:GroupName,ID:GroupId,Entrada:IpPermissions[].{Protocolo:IpProtocol,Porta:FromPort,Origem_CIDR:IpRanges[].CidrIp|join(`,`,@),Origem_SG:UserIdGroupPairs[].GroupId|join(`,`,@),Origem_PrefixList:PrefixListIds[].PrefixListId|join(`,`,@)},Saida:IpPermissionsEgress[].{Protocolo:IpProtocol,Porta:FromPort,Destino_CIDR:IpRanges[].CidrIp|join(`,`,@),Destino_SG:UserIdGroupPairs[].GroupId|join(`,`,@)},Tags:Tags[?Key!=`Name`]|sort_by(@,&Key)[].join(`=`,[Key,Value])|join(`, `,@)}' \
  --output json

log "Pronto. IDs salvos em infra/.state/outputs.env (SG_ALB_ID, SG_APP_ID, SG_WORKER_ID, SG_DB_ID, CF_PREFIX_LIST_ID)."
