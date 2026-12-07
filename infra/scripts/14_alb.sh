#!/usr/bin/env bash
# Report 14 — Application Load Balancer e target group.
# Issue #83 · ARQUITETURA.md §8.15 · docs/aws/report_14_alb.md
#
# Como rodar (AWS CloudShell, na raiz do repositório):
#   export OWNER=SeuNome
#   bash infra/scripts/14_alb.sh
#
# Cria:
#   - proto2-tg-app: target group HTTP:80 (tipo instance), health check em
#     /api/health/live, deregistration delay de 30 s, sem stickiness
#   - proto2-alb: ALB internet-facing nas subnets públicas A e B, com o proto2-sg-alb
#   - listener HTTP:80: ação padrão 403 fixa; regra de prioridade 1 encaminha para o
#     proto2-tg-app só quando o header X-Origin-Verify traz o segredo
# Cria se ainda não existir:
#   - /proto2/infra/ORIGIN_VERIFY_SECRET (normalmente criado pelo 12_iam_ssm.sh, #81)
#
# Pré-requisitos: proto1-vpc e subnets públicas (report 01), proto2-sg-alb (report 13).
# Todos são buscados pelo nome. O target group nasce vazio: quem registra as
# instâncias é o ASG do app (#85).
# Script linear (ARQUITETURA.md §10.5). Aborta se o proto2-alb ou o proto2-tg-app
# já existir.
#
# O valor do segredo nunca é impresso: ele vai da Parameter Store direto para a
# condição da regra do listener.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PROJECT=proto2
# shellcheck source=infra/scripts/00_env.sh
source "${SCRIPT_DIR}/00_env.sh"
# shellcheck source=infra/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

require_env

# Recursos da sprint 1 usados sem alteração: o nome e as tags continuam proto1 (ADR-019).
VPC_NAME="proto1-vpc"
SUBNET_A_NAME="proto1-public-a"
SUBNET_B_NAME="proto1-public-b"

SG_ALB_NAME="${PROJECT}-sg-alb"
ALB_NAME="${PROJECT}-alb"
TG_NAME="${PROJECT}-tg-app"
HEALTH_PATH="/api/health/live"
ORIGIN_HEADER="X-Origin-Verify"
ORIGIN_SECRET_PARAM="/proto2/infra/ORIGIN_VERIFY_SECRET"

# Tags no formato do ELBv2 (Key=...,Value=...), com Name, Project e Owner.
elb_tags() {
  printf 'Key=Name,Value=%s Key=Project,Value=%s Key=Owner,Value=%s' "$1" "${PROJECT}" "${OWNER}"
}

# ---------------------------------------------------------------------------
# 0. Recursos existentes: VPC, subnets públicas, SG do ALB e segredo de origem
# ---------------------------------------------------------------------------
log "0/6 Localizando a ${VPC_NAME}, as subnets públicas, o ${SG_ALB_NAME} e o segredo de origem"
VPC_ID="$(aws ec2 describe-vpcs \
  --filters "Name=tag:Name,Values=${VPC_NAME}" \
  --query 'Vpcs[0].VpcId' --output text)"
[ "${VPC_ID}" != "None" ] || fail "${VPC_NAME} não encontrada (report 01)."
save_output VPC_ID "${VPC_ID}"

SUBNET_PUBLIC_A_ID="$(aws ec2 describe-subnets \
  --filters "Name=vpc-id,Values=${VPC_ID}" "Name=tag:Name,Values=${SUBNET_A_NAME}" \
  --query 'Subnets[0].SubnetId' --output text)"
[ "${SUBNET_PUBLIC_A_ID}" != "None" ] || fail "${SUBNET_A_NAME} não encontrada (report 01)."
save_output SUBNET_PUBLIC_A_ID "${SUBNET_PUBLIC_A_ID}"

SUBNET_PUBLIC_B_ID="$(aws ec2 describe-subnets \
  --filters "Name=vpc-id,Values=${VPC_ID}" "Name=tag:Name,Values=${SUBNET_B_NAME}" \
  --query 'Subnets[0].SubnetId' --output text)"
[ "${SUBNET_PUBLIC_B_ID}" != "None" ] || fail "${SUBNET_B_NAME} não encontrada (report 01)."
save_output SUBNET_PUBLIC_B_ID "${SUBNET_PUBLIC_B_ID}"

SG_ALB_ID="$(aws ec2 describe-security-groups \
  --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=${SG_ALB_NAME}" \
  --query 'SecurityGroups[0].GroupId' --output text)"
[ "${SG_ALB_ID}" != "None" ] || fail "${SG_ALB_NAME} não encontrado (report 13, #82)."
save_output SG_ALB_ID "${SG_ALB_ID}"

# Proteção contra execução dupla: os nomes do ALB e do target group são únicos na região.
if aws elbv2 describe-load-balancers --names "${ALB_NAME}" >/dev/null 2>&1; then
  fail "Já existe ${ALB_NAME}. Veja a seção 11 do report 14 antes de rodar de novo."
fi
if aws elbv2 describe-target-groups --names "${TG_NAME}" >/dev/null 2>&1; then
  fail "Já existe ${TG_NAME}. Veja a seção 11 do report 14 antes de rodar de novo."
fi

# O segredo normalmente já foi criado pelo 12_iam_ssm.sh (#81). Se não existir, o
# script o cria com o mesmo formato (32 bytes aleatórios em hexadecimal), como a issue pede.
if aws ssm get-parameter --name "${ORIGIN_SECRET_PARAM}" >/dev/null 2>&1; then
  printf '    %s já existe (criado pelo report 12) e será usado.\n' "${ORIGIN_SECRET_PARAM}"
else
  command -v openssl >/dev/null 2>&1 || fail "openssl não encontrado."
  aws ssm put-parameter \
    --name "${ORIGIN_SECRET_PARAM}" \
    --description "proto2: segredo de verificacao da origem no ALB" \
    --type SecureString \
    --value "$(openssl rand -hex 32)" \
    --tags "Key=Project,Value=proto2" "Key=Owner,Value=${OWNER}" >/dev/null
  printf '    %s não existia e foi criado agora.\n' "${ORIGIN_SECRET_PARAM}"
fi
ORIGIN_SECRET="$(aws ssm get-parameter --name "${ORIGIN_SECRET_PARAM}" \
  --with-decryption --query Parameter.Value --output text)"
# A condição de header do ALB aceita até 128 caracteres e trata * e ? como curinga.
case "${ORIGIN_SECRET}" in
  ''|*[!0-9a-f]*) fail "${ORIGIN_SECRET_PARAM} deve ter somente caracteres hexadecimais." ;;
esac
[ "${#ORIGIN_SECRET}" -le 128 ] || fail "${ORIGIN_SECRET_PARAM} passa de 128 caracteres."

printf 'Região: %s · VPC: %s · Owner: %s\n' "${AWS_REGION}" "${VPC_ID}" "${OWNER}"

# ---------------------------------------------------------------------------
# 1. Target group proto2-tg-app
#    Tipo instance, HTTP:80 (o Nginx de cada instância do app). Health check em
#    /api/health/live, que não consulta o banco (ADR-027): uma oscilação do RDS
#    não derruba todas as instâncias. 15 s de intervalo, 2 sucessos para entrar,
#    3 falhas para sair, só o código 200 conta.
# ---------------------------------------------------------------------------
log "1/6 Criando o target group ${TG_NAME}"
# shellcheck disable=SC2046  # elb_tags devolve vários argumentos de propósito
TG_APP_ARN="$(aws elbv2 create-target-group \
  --name "${TG_NAME}" \
  --protocol HTTP --port 80 \
  --vpc-id "${VPC_ID}" \
  --target-type instance \
  --health-check-protocol HTTP \
  --health-check-port traffic-port \
  --health-check-path "${HEALTH_PATH}" \
  --health-check-interval-seconds 15 \
  --health-check-timeout-seconds 5 \
  --healthy-threshold-count 2 \
  --unhealthy-threshold-count 3 \
  --matcher HttpCode=200 \
  --tags $(elb_tags "${TG_NAME}") \
  --query 'TargetGroups[0].TargetGroupArn' --output text)"
save_output TG_APP_ARN "${TG_APP_ARN}"

# Deregistration delay de 30 s (padrão: 300 s): no instance refresh e no scale-in,
# a instância que sai termina as requisições em andamento sem atrasar a troca.
# As requisições da API são curtas; o upload vai direto ao S3 (ADR-022).
aws elbv2 modify-target-group-attributes \
  --target-group-arn "${TG_APP_ARN}" \
  --attributes Key=deregistration_delay.timeout_seconds,Value=30 Key=stickiness.enabled,Value=false \
  >/dev/null

# ---------------------------------------------------------------------------
# 2. ALB proto2-alb
#    Internet-facing, mas alcançável só pela CloudFront: o proto2-sg-alb aceita a
#    porta 80 somente da prefix list da CloudFront (report 13). Duas subnets
#    públicas em AZs diferentes (o ALB exige pelo menos duas); a subnet pública B
#    estava reservada para isso desde a sprint 1. As subnets não são alteradas, por
#    isso continuam com Project=proto1.
# ---------------------------------------------------------------------------
log "2/6 Criando o ${ALB_NAME} (leva de 2 a 5 minutos para ficar ativo)"
# shellcheck disable=SC2046
ALB_ARN="$(aws elbv2 create-load-balancer \
  --name "${ALB_NAME}" \
  --type application \
  --scheme internet-facing \
  --ip-address-type ipv4 \
  --subnets "${SUBNET_PUBLIC_A_ID}" "${SUBNET_PUBLIC_B_ID}" \
  --security-groups "${SG_ALB_ID}" \
  --tags $(elb_tags "${ALB_NAME}") \
  --query 'LoadBalancers[0].LoadBalancerArn' --output text)"
save_output ALB_ARN "${ALB_ARN}"

aws elbv2 wait load-balancer-available --load-balancer-arns "${ALB_ARN}"
ALB_DNS="$(aws elbv2 describe-load-balancers --load-balancer-arns "${ALB_ARN}" \
  --query 'LoadBalancers[0].DNSName' --output text)"
save_output ALB_DNS "${ALB_DNS}"

# Idle timeout fica no padrão de 60 s: nenhuma rota da API passa disso e o upload
# não atravessa o ALB.

# ---------------------------------------------------------------------------
# 3. Listener HTTP:80 com ação padrão 403
#    Quem chegar sem o header certo recebe 403 fixo, sem tocar nas instâncias.
#    HTTP e não HTTPS: o HTTPS termina na CloudFront (ADR-020); o trecho
#    CloudFront → ALB fica dentro da rede da AWS.
# ---------------------------------------------------------------------------
log "3/6 Criando o listener HTTP:80 (ação padrão: 403)"
# shellcheck disable=SC2046
LISTENER_ARN="$(aws elbv2 create-listener \
  --load-balancer-arn "${ALB_ARN}" \
  --protocol HTTP --port 80 \
  --default-actions '[{"Type": "fixed-response", "FixedResponseConfig": {"StatusCode": "403", "ContentType": "text/plain", "MessageBody": "Acesso direto nao permitido"}}]' \
  --tags $(elb_tags "${ALB_NAME}-http") \
  --query 'Listeners[0].ListenerArn' --output text)"
save_output LISTENER_ARN "${LISTENER_ARN}"

# ---------------------------------------------------------------------------
# 4. Regra de prioridade 1: header X-Origin-Verify = segredo → proto2-tg-app
#    O SG sozinho aceitaria qualquer distribuição CloudFront, inclusive de
#    terceiros; só a nossa (#84) envia o header com o segredo.
# ---------------------------------------------------------------------------
log "4/6 Criando a regra do header ${ORIGIN_HEADER} → ${TG_NAME}"
# shellcheck disable=SC2046
RULE_ARN="$(aws elbv2 create-rule \
  --listener-arn "${LISTENER_ARN}" \
  --priority 1 \
  --conditions "[{\"Field\": \"http-header\", \"HttpHeaderConfig\": {\"HttpHeaderName\": \"${ORIGIN_HEADER}\", \"Values\": [\"${ORIGIN_SECRET}\"]}}]" \
  --actions "[{\"Type\": \"forward\", \"TargetGroupArn\": \"${TG_APP_ARN}\"}]" \
  --tags $(elb_tags "${ALB_NAME}-origin-verify") \
  --query 'Rules[0].RuleArn' --output text)"
save_output RULE_ARN "${RULE_ARN}"
unset ORIGIN_SECRET

# ---------------------------------------------------------------------------
# 5. Verificação da configuração (colar no report 14, seção 7). Nenhuma consulta
#    mostra o valor do header.
# ---------------------------------------------------------------------------
log "5/6 Verificação da configuração"
aws elbv2 describe-load-balancers --load-balancer-arns "${ALB_ARN}" \
  --query 'LoadBalancers[0].{Nome:LoadBalancerName,Estado:State.Code,Esquema:Scheme,DNS:DNSName,SG:SecurityGroups|join(`,`,@),Subnets:AvailabilityZones[].join(`=`,[ZoneName,SubnetId])|join(`, `,@)}' \
  --output json
aws elbv2 describe-target-groups --target-group-arns "${TG_APP_ARN}" \
  --query 'TargetGroups[0].{Nome:TargetGroupName,Protocolo:Protocol,Porta:Port,Tipo:TargetType,HealthCheck:HealthCheckPath,Intervalo:HealthCheckIntervalSeconds,Timeout:HealthCheckTimeoutSeconds,Saudavel:HealthyThresholdCount,NaoSaudavel:UnhealthyThresholdCount,Codigo:Matcher.HttpCode,ALB:LoadBalancerArns|length(@)}' \
  --output json
aws elbv2 describe-target-group-attributes --target-group-arn "${TG_APP_ARN}" \
  --query 'Attributes[?Key==`deregistration_delay.timeout_seconds` || Key==`stickiness.enabled`]' \
  --output table
aws elbv2 describe-rules --listener-arn "${LISTENER_ARN}" \
  --query 'Rules[].{Prioridade:Priority,Condicao:Conditions[0].Field,Header:Conditions[0].HttpHeaderConfig.HttpHeaderName,Acao:Actions[0].Type,Resposta:Actions[0].FixedResponseConfig.StatusCode}' \
  --output table

# ---------------------------------------------------------------------------
# 6. Saúde dos alvos: vazio até o ASG do app (#85) registrar instâncias
# ---------------------------------------------------------------------------
log "6/6 Saúde dos alvos do ${TG_NAME} (vazio até a #85)"
aws elbv2 describe-target-health --target-group-arn "${TG_APP_ARN}" \
  --query 'TargetHealthDescriptions[].{Instancia:Target.Id,Estado:TargetHealth.State,Motivo:TargetHealth.Reason}' \
  --output table

log "Pronto. ${ALB_NAME}: http://${ALB_DNS} (só a CloudFront alcança)."
log "IDs salvos em infra/.state/outputs.env (TG_APP_ARN, ALB_ARN, ALB_DNS, LISTENER_ARN, RULE_ARN)."
