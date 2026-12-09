#!/usr/bin/env bash
# Report 17 — Auto Scaling dos workers pela fila.
# Issue #86 · ARQUITETURA.md §8.18 e §8.19 · docs/aws/report_17_asg_worker.md
#
# Como rodar (AWS CloudShell, na raiz do repositório):
#   export OWNER=SeuNome
#   bash infra/scripts/17_asg_worker.sh
# Opcional (ações agendadas com mínimo 1, horário de Brasília, 08:00–22:00):
#   DEMO_DAY=2026-12-09        dia da apresentação (padrão)
#   LOAD_TEST_DAY=2026-12-08   dia do teste de carga (#88); sem valor, não cria a ação
#
# Cria:
#   - log group /proto2/worker (retenção de 7 dias), destino do driver awslogs;
#   - launch template proto2-lt-worker (c7i-flex.large, proto2-sg-worker,
#     proto2-worker-role, IMDSv2, user data infra/ec2/user-data-worker.sh);
#   - ASG proto2-asg-worker (mínimo 0, máximo 3, public-a/b, health check EC2);
#   - políticas de step scaling proto2-worker-scale-out e proto2-worker-scale-in;
#   - alarmes proto2-worker-backlog-high e proto2-worker-backlog-empty;
#   - ações agendadas com mínimo 1 na apresentação (e no teste de carga, se informado).
#
# Pré-requisitos: rede (report 01), proto2-sg-worker (report 13), proto2-worker-role
# e /proto2/prod/* (report 12), fila proto2-media-jobs (report 11) e o parâmetro
# /proto2/prod/IMAGE_TAG com um SHA publicado no GHCR (report 17, seção 2).
# Tudo é buscado pelo nome. Script linear (ARQUITETURA.md §10.5): recria o grupo numa
# conta limpa e aborta se o launch template ou o ASG já existirem.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PROJECT=proto2
# shellcheck source=infra/scripts/00_env.sh
source "${SCRIPT_DIR}/00_env.sh"
# shellcheck source=infra/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

require_env

# Recursos reaproveitados da sprint 1: o nome continua proto1-* (ADR-019)
VPC_NAME="proto1-vpc"
SUBNET_A_NAME="proto1-public-a"
SUBNET_B_NAME="proto1-public-b"

SG_WORKER_NAME="${PROJECT}-sg-worker"
INSTANCE_PROFILE_NAME="${PROJECT}-worker-role"
QUEUE_NAME="${PROJECT}-media-jobs"
LT_NAME="${PROJECT}-lt-worker"
ASG_NAME="${PROJECT}-asg-worker"
INSTANCE_NAME="${PROJECT}-worker"
LOG_GROUP="/${PROJECT}/worker"
ALARM_HIGH="${PROJECT}-worker-backlog-high"
ALARM_EMPTY="${PROJECT}-worker-backlog-empty"
POLICY_OUT="${PROJECT}-worker-scale-out"
POLICY_IN="${PROJECT}-worker-scale-in"

# ARQUITETURA.md §8.18 e ADR-028
INSTANCE_TYPE="c7i-flex.large"   # 2 vCPU e 4 GB, sem créditos de CPU limitando o FFmpeg
ROOT_VOLUME_GB=20
MIN_SIZE=0
MAX_SIZE=3
LOG_RETENTION_DAYS=7
EMPTY_MINUTES=10                 # fila vazia (visíveis + em processamento) por 10 min → 0
WARMUP_SECONDS=300               # boot + Docker + pull da imagem (~3–4 min)
# A AMI é resolvida pelo launch template a cada instância nova (sempre a mais recente)
AMI_PARAMETER="/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
USER_DATA_FILE="${SCRIPT_DIR}/../ec2/user-data-worker.sh"

DEMO_DAY="${DEMO_DAY:-2026-12-09}"
LOAD_TEST_DAY="${LOAD_TEST_DAY:-}"
WINDOW_FROM="08:00"              # horário de Brasília (UTC-3)
WINDOW_TO="22:00"

[ -f "${USER_DATA_FILE}" ] || fail "User data não encontrado em ${USER_DATA_FILE}."

# ---------------------------------------------------------------------------
# 0. Recursos dos reports anteriores e proteção contra execução dupla
# ---------------------------------------------------------------------------
log "0/7 Localizando rede, SG, role, fila e IMAGE_TAG"
VPC_ID="$(aws ec2 describe-vpcs \
  --filters "Name=tag:Name,Values=${VPC_NAME}" \
  --query 'Vpcs[0].VpcId' --output text)"
[ "${VPC_ID}" != "None" ] || fail "${VPC_NAME} não encontrada (report 01)."

subnet_id() {
  aws ec2 describe-subnets \
    --filters "Name=vpc-id,Values=${VPC_ID}" "Name=tag:Name,Values=$1" \
    --query 'Subnets[0].SubnetId' --output text
}
SUBNET_PUBLIC_A_ID="$(subnet_id "${SUBNET_A_NAME}")"
SUBNET_PUBLIC_B_ID="$(subnet_id "${SUBNET_B_NAME}")"
[ "${SUBNET_PUBLIC_A_ID}" != "None" ] || fail "${SUBNET_A_NAME} não encontrada (report 01)."
[ "${SUBNET_PUBLIC_B_ID}" != "None" ] || fail "${SUBNET_B_NAME} não encontrada (report 01)."

SG_WORKER_ID="$(aws ec2 describe-security-groups \
  --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=${SG_WORKER_NAME}" \
  --query 'SecurityGroups[0].GroupId' --output text)"
[ "${SG_WORKER_ID}" != "None" ] || fail "${SG_WORKER_NAME} não encontrado (report 13)."

# Sem AmazonSSMManagedInstanceCore não há Session Manager, e a instância não tem SSH
PROFILE_ROLE="$(aws iam get-instance-profile \
  --instance-profile-name "${INSTANCE_PROFILE_NAME}" \
  --query 'InstanceProfile.Roles[0].RoleName' --output text 2>/dev/null)" \
  || fail "Instance profile ${INSTANCE_PROFILE_NAME} não encontrado (report 12)."
ROLE_POLICIES="$(aws iam list-attached-role-policies --role-name "${PROFILE_ROLE}" \
  --query 'AttachedPolicies[].PolicyName' --output text)"
for policy in AmazonSSMManagedInstanceCore CloudWatchAgentServerPolicy; do
  grep -qw "${policy}" <<<"${ROLE_POLICIES}" \
    || fail "A role ${PROFILE_ROLE} não tem a policy ${policy} (report 12)."
done

QUEUE_URL="$(aws sqs get-queue-url --queue-name "${QUEUE_NAME}" \
  --query QueueUrl --output text 2>/dev/null)" \
  || fail "Fila ${QUEUE_NAME} não encontrada (report 11)."

# Sem IMAGE_TAG o user data não sabe qual imagem baixar e a instância sobe sem worker
IMAGE_TAG_VALUE="$(aws ssm get-parameter --name "/${PROJECT}/prod/IMAGE_TAG" \
  --with-decryption --query 'Parameter.Value' --output text 2>/dev/null)" \
  || fail "/${PROJECT}/prod/IMAGE_TAG não existe. Veja a seção 2 do report 17."

if aws ec2 describe-launch-templates --launch-template-names "${LT_NAME}" >/dev/null 2>&1; then
  fail "Já existe o launch template ${LT_NAME}. Veja a seção 11 do report 17 antes de rodar de novo."
fi
EXISTING_ASG="$(aws autoscaling describe-auto-scaling-groups \
  --auto-scaling-group-names "${ASG_NAME}" \
  --query 'length(AutoScalingGroups)' --output text)"
[ "${EXISTING_ASG}" = "0" ] \
  || fail "Já existe o ASG ${ASG_NAME}. Veja a seção 11 do report 17 antes de rodar de novo."

save_output VPC_ID "${VPC_ID}"
save_output SUBNET_PUBLIC_A_ID "${SUBNET_PUBLIC_A_ID}"
save_output SUBNET_PUBLIC_B_ID "${SUBNET_PUBLIC_B_ID}"
save_output SG_WORKER_ID "${SG_WORKER_ID}"
printf 'Região: %s · Fila: %s · IMAGE_TAG: %s · Owner: %s\n' \
  "${AWS_REGION}" "${QUEUE_NAME}" "${IMAGE_TAG_VALUE}" "${OWNER}"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

# ---------------------------------------------------------------------------
# 1. Log group dos containers. As instâncias são efêmeras: sem o CloudWatch Logs,
#    o log de um job some quando o scale-in encerra a instância (ARQ §8.19).
# ---------------------------------------------------------------------------
log "1/7 Log group ${LOG_GROUP} (retenção de ${LOG_RETENTION_DAYS} dias)"
EXISTING_LOG_GROUP="$(aws logs describe-log-groups \
  --log-group-name-prefix "${LOG_GROUP}" \
  --query "logGroups[?logGroupName=='${LOG_GROUP}'] | length(@)" --output text)"
if [ "${EXISTING_LOG_GROUP}" = "0" ]; then
  aws logs create-log-group --log-group-name "${LOG_GROUP}" \
    --tags "Project=${PROJECT},Owner=${OWNER}"
else
  printf '    %s já existe; só a retenção é ajustada\n' "${LOG_GROUP}"
fi
aws logs put-retention-policy --log-group-name "${LOG_GROUP}" \
  --retention-in-days "${LOG_RETENTION_DAYS}"

# ---------------------------------------------------------------------------
# 2. Launch template proto2-lt-worker
#    - AMI por "resolve:ssm": cada instância nova usa o Amazon Linux 2023 mais recente.
#    - c7i-flex.large não é burstable: não tem créditos de CPU (ADR-028).
#    - Sem key pair e sem porta 22 (o SG não tem entrada): acesso só pelo Session Manager.
#    - IMDSv2 obrigatório com hop limit 2: o worker roda em container e precisa das
#      credenciais da role para S3 e SQS (ADR-013).
#    - Disco gp3 de 20 GB criptografado: cabe a imagem do worker com FFmpeg e o
#      diretório temporário de um vídeo de até 100 MB com as versões.
#    - Tags de instância e volume: o ASG cria as instâncias a partir daqui.
# ---------------------------------------------------------------------------
log "2/7 Launch template ${LT_NAME} (${INSTANCE_TYPE})"
USER_DATA_B64="$(base64 -w0 "${USER_DATA_FILE}")"
resource_tags() {
  printf '[{"Key":"Name","Value":"%s"},{"Key":"Project","Value":"%s"},{"Key":"Owner","Value":"%s"}]' \
    "$1" "${PROJECT}" "${OWNER}"
}
cat > "${TMP_DIR}/lt-data.json" <<EOF
{
  "ImageId": "resolve:ssm:${AMI_PARAMETER}",
  "InstanceType": "${INSTANCE_TYPE}",
  "IamInstanceProfile": {"Name": "${INSTANCE_PROFILE_NAME}"},
  "SecurityGroupIds": ["${SG_WORKER_ID}"],
  "MetadataOptions": {"HttpEndpoint": "enabled", "HttpTokens": "required", "HttpPutResponseHopLimit": 2},
  "BlockDeviceMappings": [{
    "DeviceName": "/dev/xvda",
    "Ebs": {"VolumeSize": ${ROOT_VOLUME_GB}, "VolumeType": "gp3", "Encrypted": true, "DeleteOnTermination": true}
  }],
  "UserData": "${USER_DATA_B64}",
  "TagSpecifications": [
    {"ResourceType": "instance", "Tags": $(resource_tags "${INSTANCE_NAME}")},
    {"ResourceType": "volume", "Tags": $(resource_tags "${INSTANCE_NAME}-root")}
  ]
}
EOF
LT_ID="$(aws ec2 create-launch-template \
  --launch-template-name "${LT_NAME}" \
  --version-description "Worker: c7i-flex.large, AL2023, user-data-worker.sh (#86)" \
  --launch-template-data "file://${TMP_DIR}/lt-data.json" \
  --tag-specifications "$(tag_spec launch-template "${LT_NAME}")" \
  --query 'LaunchTemplate.LaunchTemplateId' --output text)"
save_output LT_WORKER_ID "${LT_ID}"

# ---------------------------------------------------------------------------
# 3. ASG proto2-asg-worker
#    - Mínimo 0: sem vídeo ou áudio na fila, nenhuma instância ligada (ADR-032).
#    - Duas AZs (public-a/b, ADR-026): sem entrada da internet, só conexões de saída.
#    - Health check EC2: o worker não recebe tráfego, então não há target group.
#    - $Latest: uma versão nova do launch template vale para as próximas instâncias.
#    - Métricas do grupo (capacidade desejada, InService) a cada 1 min, sem custo:
#      são o gráfico da verificação.
# ---------------------------------------------------------------------------
log "3/7 Auto Scaling group ${ASG_NAME} (mínimo ${MIN_SIZE}, máximo ${MAX_SIZE})"
aws autoscaling create-auto-scaling-group \
  --auto-scaling-group-name "${ASG_NAME}" \
  --launch-template "LaunchTemplateId=${LT_ID},Version=\$Latest" \
  --min-size "${MIN_SIZE}" --max-size "${MAX_SIZE}" --desired-capacity 0 \
  --vpc-zone-identifier "${SUBNET_PUBLIC_A_ID},${SUBNET_PUBLIC_B_ID}" \
  --health-check-type EC2 --health-check-grace-period "${WARMUP_SECONDS}" \
  --tags "Key=Project,Value=${PROJECT},PropagateAtLaunch=false" \
  "Key=Owner,Value=${OWNER},PropagateAtLaunch=false"
aws autoscaling enable-metrics-collection \
  --auto-scaling-group-name "${ASG_NAME}" --granularity 1Minute

# ---------------------------------------------------------------------------
# 4. Políticas de step scaling com capacidade exata (ADR-021)
#    Os intervalos são relativos ao limiar do alarme high (1 mensagem):
#      1–3 visíveis → 1 instância; 4–7 → 2; 8 ou mais → 3.
#    O scale-in leva a 0 quando o alarme empty dispara.
# ---------------------------------------------------------------------------
log "4/7 Políticas ${POLICY_OUT} e ${POLICY_IN}"
POLICY_OUT_ARN="$(aws autoscaling put-scaling-policy \
  --auto-scaling-group-name "${ASG_NAME}" \
  --policy-name "${POLICY_OUT}" \
  --policy-type StepScaling \
  --adjustment-type ExactCapacity \
  --metric-aggregation-type Maximum \
  --estimated-instance-warmup "${WARMUP_SECONDS}" \
  --step-adjustments \
  "MetricIntervalLowerBound=0,MetricIntervalUpperBound=3,ScalingAdjustment=1" \
  "MetricIntervalLowerBound=3,MetricIntervalUpperBound=7,ScalingAdjustment=2" \
  "MetricIntervalLowerBound=7,ScalingAdjustment=3" \
  --query PolicyARN --output text)"
POLICY_IN_ARN="$(aws autoscaling put-scaling-policy \
  --auto-scaling-group-name "${ASG_NAME}" \
  --policy-name "${POLICY_IN}" \
  --policy-type StepScaling \
  --adjustment-type ExactCapacity \
  --metric-aggregation-type Maximum \
  --step-adjustments "MetricIntervalUpperBound=0,ScalingAdjustment=0" \
  --query PolicyARN --output text)"

# ---------------------------------------------------------------------------
# 5. Alarmes
#    high: ApproximateNumberOfMessagesVisible ≥ 1 no último minuto (métrica de 1 min do
#      SQS). Sem dado = fila parada = não dispara.
#    empty: visíveis + em processamento (NotVisible) = 0 por 10 min seguidos (metric math).
#      Contar as em processamento impede desligar um worker no meio de um job. Sem dado
#      (fila inativa, sem worker fazendo polling) também conta como vazia.
# ---------------------------------------------------------------------------
log "5/7 Alarmes ${ALARM_HIGH} e ${ALARM_EMPTY}"
aws cloudwatch put-metric-alarm \
  --alarm-name "${ALARM_HIGH}" \
  --alarm-description "Mensagens visiveis na ${QUEUE_NAME}: escala os workers (1-3 = 1, 4-7 = 2, 8+ = 3 instancias)" \
  --namespace AWS/SQS --metric-name ApproximateNumberOfMessagesVisible \
  --dimensions "Name=QueueName,Value=${QUEUE_NAME}" \
  --statistic Maximum --period 60 --evaluation-periods 1 \
  --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold \
  --treat-missing-data notBreaching \
  --alarm-actions "${POLICY_OUT_ARN}" \
  --tags "Key=Project,Value=${PROJECT}" "Key=Owner,Value=${OWNER}"

sqs_metric() {
  printf '{"Id":"%s","ReturnData":false,"MetricStat":{"Period":60,"Stat":"Maximum","Metric":{"Namespace":"AWS/SQS","MetricName":"%s","Dimensions":[{"Name":"QueueName","Value":"%s"}]}}}' \
    "$1" "$2" "${QUEUE_NAME}"
}
cat > "${TMP_DIR}/empty-metrics.json" <<EOF
[
  $(sqs_metric visiveis ApproximateNumberOfMessagesVisible),
  $(sqs_metric em_processamento ApproximateNumberOfMessagesNotVisible),
  {"Id": "backlog", "Expression": "visiveis + em_processamento", "Label": "Mensagens visiveis + em processamento", "ReturnData": true}
]
EOF
aws cloudwatch put-metric-alarm \
  --alarm-name "${ALARM_EMPTY}" \
  --alarm-description "${QUEUE_NAME} vazia por ${EMPTY_MINUTES} min (visiveis + em processamento): workers para 0" \
  --metrics "file://${TMP_DIR}/empty-metrics.json" \
  --evaluation-periods "${EMPTY_MINUTES}" --datapoints-to-alarm "${EMPTY_MINUTES}" \
  --threshold 0 --comparison-operator LessThanOrEqualToThreshold \
  --treat-missing-data breaching \
  --alarm-actions "${POLICY_IN_ARN}" \
  --tags "Key=Project,Value=${PROJECT}" "Key=Owner,Value=${OWNER}"

# ---------------------------------------------------------------------------
# 6. Ações agendadas: mínimo 1 das 08:00 às 22:00 (Brasília) no dia da apresentação
#    e, se informado, no do teste de carga. Evitam a partida a frio (~3–4 min) do
#    primeiro vídeo. No fim, o mínimo volta a 0 e o alarme empty desliga o worker
#    quando a fila esvaziar (sem interromper job).
# ---------------------------------------------------------------------------
log "6/7 Ações agendadas (mínimo 1)"
schedule_min1() {
  local label="$1" day="$2" start end
  start="$(date -u -d "${day} ${WINDOW_FROM} -0300" +%Y-%m-%dT%H:%M:%SZ)"
  end="$(date -u -d "${day} ${WINDOW_TO} -0300" +%Y-%m-%dT%H:%M:%SZ)"
  if [ "$(date -u -d "${start}" +%s)" -le "$(date -u +%s)" ]; then
    printf '    %s (%s): horário já passou, ação não criada\n' "${label}" "${day}"
    return
  fi
  aws autoscaling put-scheduled-update-group-action \
    --auto-scaling-group-name "${ASG_NAME}" \
    --scheduled-action-name "${PROJECT}-worker-${label}-inicio" \
    --start-time "${start}" --min-size 1
  aws autoscaling put-scheduled-update-group-action \
    --auto-scaling-group-name "${ASG_NAME}" \
    --scheduled-action-name "${PROJECT}-worker-${label}-fim" \
    --start-time "${end}" --min-size 0
  printf '    %s: mínimo 1 de %s a %s (UTC)\n' "${label}" "${start}" "${end}"
}
schedule_min1 apresentacao "${DEMO_DAY}"
if [ -n "${LOAD_TEST_DAY}" ]; then
  schedule_min1 carga "${LOAD_TEST_DAY}"
else
  printf '    teste de carga: LOAD_TEST_DAY sem valor (comando na seção 8 do report 17)\n'
fi

# ---------------------------------------------------------------------------
# 7. Verificação (colar no report 17, seção 7)
# ---------------------------------------------------------------------------
log "7/7 Verificação"
aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "${ASG_NAME}" \
  --query 'AutoScalingGroups[0].{Nome:AutoScalingGroupName,Min:MinSize,Max:MaxSize,Desejada:DesiredCapacity,HealthCheck:HealthCheckType,Subnets:VPCZoneIdentifier,LaunchTemplate:LaunchTemplate.LaunchTemplateName}' \
  --output table
aws autoscaling describe-policies --auto-scaling-group-name "${ASG_NAME}" \
  --query 'ScalingPolicies[].{Politica:PolicyName,Tipo:PolicyType,Ajuste:AdjustmentType,Alarme:Alarms[0].AlarmName}' \
  --output table
aws cloudwatch describe-alarms --alarm-names "${ALARM_HIGH}" "${ALARM_EMPTY}" \
  --query 'MetricAlarms[].{Alarme:AlarmName,Estado:StateValue,Acao:AlarmActions[0]}' --output table
aws autoscaling describe-scheduled-actions --auto-scaling-group-name "${ASG_NAME}" \
  --query 'ScheduledUpdateGroupActions[].{Acao:ScheduledActionName,Inicio:StartTime,Min:MinSize}' \
  --output table

log "Pronto. ${ASG_NAME} em 0 instâncias, esperando mensagens na ${QUEUE_NAME}"
# Heredoc sem expansão de $(...): os comandos saem prontos para copiar
cat <<EOF
Teste de escala (report 17, seção 7), com um file_id que não existe no banco:
EOF
cat <<'EOF'
  aws sqs send-message --queue-url "$SQS_QUEUE_URL" \
    --message-body "{\"file_id\":\"$(cat /proc/sys/kernel/random/uuid)\",\"media_type\":\"video\"}"
  aws autoscaling describe-scaling-activities --auto-scaling-group-name proto2-asg-worker --max-items 5
EOF
printf '  (SQS_QUEUE_URL=%s)\n' "${QUEUE_URL}"
