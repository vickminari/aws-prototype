#!/usr/bin/env bash
# Report 19 — Health check tolerante e escala por requisições no ASG do app.
# Issue #130 · ARQUITETURA.md §8.15, §8.17 e ADR-039 · docs/aws/report_19_app_resiliencia.md
#
# Como rodar (AWS CloudShell, na raiz do repositório):
#   export OWNER=SeuNome
#   bash infra/scripts/19_app_resiliencia.sh
# Opcional:
#   REQUESTS_PER_INSTANCE=1200   alvo da política proto2-app-req (requisições por minuto
#                                por instância)
#
# Altera:
#   - proto2-tg-app: timeout do health check de 5 → 10 s e limiar de falhas de 3 → 5
#     (a instância só sai do grupo depois de 75 s sem responder, e não 45 s);
# Cria (ou substitui, se já existir):
#   - política de target tracking proto2-app-req em ALBRequestCountPerTarget.
#
# Motivo: no teste de carga da #88, a instância deixou de responder ao health check antes
# de qualquer política de escala agir. A CPU ficou ociosa (o problema era o deadlock da
# #129), então a política de CPU nunca disparou, e o ASG só trocava a instância. A política
# por requisições escala com a carga, seja qual for o gargalo.
#
# Pré-requisitos: proto2-tg-app ligado ao proto2-alb (report 14) e proto2-asg-app
# (report 16). Os dois são buscados pelo nome. Os comandos do Elastic Load Balancing e
# do Auto Scaling usados aqui substituem a configuração anterior, então rodar de novo
# não duplica nada. O proto2-tg-app já é da sprint 2: as tags não mudam.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PROJECT=proto2
# shellcheck source=infra/scripts/00_env.sh
source "${SCRIPT_DIR}/00_env.sh"
# shellcheck source=infra/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

require_env

TG_NAME="${PROJECT}-tg-app"
ASG_NAME="${PROJECT}-asg-app"
POLICY_REQ="${PROJECT}-app-req"

# Health check (report 14 → report 19). O caminho, o intervalo e o limiar de sucesso
# continuam os mesmos; só o timeout e o limiar de falhas aumentam.
HEALTH_PATH="/api/health/live"
HEALTH_INTERVAL=15
HEALTH_TIMEOUT=10        # precisa ser menor que o intervalo
HEALTHY_THRESHOLD=2
UNHEALTHY_THRESHOLD=5    # 5 × 15 s = 75 s

# Alvo calibrado com a #88: 20 usuários geraram ~340 requisições/min com a CPU em ~10%.
# 1.200/min por instância (~20 req/s, ~70 usuários) deixa folga antes do limite.
REQUESTS_PER_INSTANCE="${REQUESTS_PER_INSTANCE-1200}"
case "${REQUESTS_PER_INSTANCE}" in
  '' | *[!0-9]* | 0*) fail "REQUESTS_PER_INSTANCE deve ser um inteiro positivo (requisições por minuto)." ;;
esac

# ---------------------------------------------------------------------------
# 0. Target group, ALB e ASG
# ---------------------------------------------------------------------------
log "0/3 Localizando ${TG_NAME}, o ALB dele e ${ASG_NAME}"
TG_ARN="$(aws elbv2 describe-target-groups --names "${TG_NAME}" \
  --query 'TargetGroups[0].TargetGroupArn' --output text 2>/dev/null)" \
  || fail "Target group ${TG_NAME} não encontrado (report 14)."
ALB_ARN="$(aws elbv2 describe-target-groups --names "${TG_NAME}" \
  --query 'TargetGroups[0].LoadBalancerArns[0]' --output text)"
[ -n "${ALB_ARN}" ] && [ "${ALB_ARN}" != "None" ] \
  || fail "${TG_NAME} não está ligado a nenhum ALB (report 14)."

EXISTING_ASG="$(aws autoscaling describe-auto-scaling-groups \
  --auto-scaling-group-names "${ASG_NAME}" \
  --query 'length(AutoScalingGroups)' --output text)"
[ "${EXISTING_ASG}" = "1" ] || fail "ASG ${ASG_NAME} não encontrado (report 16)."

# ResourceLabel da métrica: app/<alb>/<id>/targetgroup/<tg>/<id>
RESOURCE_LABEL="${ALB_ARN#*:loadbalancer/}/${TG_ARN##*:}"
printf 'Região: %s · Owner: %s · ResourceLabel: %s\n' \
  "${AWS_REGION}" "${OWNER}" "${RESOURCE_LABEL}"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

# ---------------------------------------------------------------------------
# 1. Health check mais tolerante. Com 3 falhas de 5 s, um pico de 45 s fazia o ASG
#    trocar a única instância, e a substituta recebia a mesma carga sozinha.
# ---------------------------------------------------------------------------
log "1/3 Health check do ${TG_NAME}: timeout ${HEALTH_TIMEOUT} s, ${UNHEALTHY_THRESHOLD} falhas"
aws elbv2 modify-target-group \
  --target-group-arn "${TG_ARN}" \
  --health-check-path "${HEALTH_PATH}" \
  --health-check-interval-seconds "${HEALTH_INTERVAL}" \
  --health-check-timeout-seconds "${HEALTH_TIMEOUT}" \
  --healthy-threshold-count "${HEALTHY_THRESHOLD}" \
  --unhealthy-threshold-count "${UNHEALTHY_THRESHOLD}" >/dev/null

# ---------------------------------------------------------------------------
# 2. Política proto2-app-req: o Auto Scaling mantém cada instância perto do alvo de
#    requisições por minuto. As políticas de CPU e memória (report 16) continuam: o
#    scale-out acontece se qualquer uma pedir; o scale-in, só quando as três permitem.
#    As requisições do health check do ALB não entram na métrica.
# ---------------------------------------------------------------------------
log "2/3 Política ${POLICY_REQ} (${REQUESTS_PER_INSTANCE} requisições/min por instância)"
cat > "${TMP_DIR}/policy-req.json" <<EOF
{
  "PredefinedMetricSpecification": {
    "PredefinedMetricType": "ALBRequestCountPerTarget",
    "ResourceLabel": "${RESOURCE_LABEL}"
  },
  "TargetValue": ${REQUESTS_PER_INSTANCE}.0
}
EOF
aws autoscaling put-scaling-policy \
  --auto-scaling-group-name "${ASG_NAME}" \
  --policy-name "${POLICY_REQ}" \
  --policy-type TargetTrackingScaling \
  --target-tracking-configuration "file://${TMP_DIR}/policy-req.json" >/dev/null

# ---------------------------------------------------------------------------
# 3. Verificação (colar no report 19, seção 4)
# ---------------------------------------------------------------------------
log "3/3 Verificação"
aws elbv2 describe-target-groups --target-group-arns "${TG_ARN}" \
  --query 'TargetGroups[0].{Nome:TargetGroupName,HealthCheck:HealthCheckPath,Intervalo:HealthCheckIntervalSeconds,Timeout:HealthCheckTimeoutSeconds,Saudavel:HealthyThresholdCount,NaoSaudavel:UnhealthyThresholdCount}' \
  --output table
aws autoscaling describe-policies --auto-scaling-group-name "${ASG_NAME}" \
  --query 'ScalingPolicies[].{Politica:PolicyName,Metrica:TargetTrackingConfiguration.PredefinedMetricSpecification.PredefinedMetricType || TargetTrackingConfiguration.CustomizedMetricSpecification.MetricName,Alvo:TargetTrackingConfiguration.TargetValue,Alarmes:length(Alarms)}' \
  --output table

log "Pronto. ${TG_NAME} com health check tolerante e ${ASG_NAME} com a política ${POLICY_REQ}"
