#!/usr/bin/env bash
# Report 16 — Launch template e Auto Scaling da aplicação.
# Issue #85 · ARQUITETURA.md §8.17 e §8.19 · docs/aws/report_16_asg_app.md
#
# Como rodar (AWS CloudShell, na raiz do repositório):
#   export OWNER=SeuNome
#   bash infra/scripts/16_asg_app.sh
# Opcional:
#   NIGHTLY_SCHEDULE=0   não cria as ações agendadas (grupo ligado 24 h)
#   STOP_HOUR=0 START_HOUR=7   horas (Brasília) em que o grupo vai a 0 e volta a 1
#
# Cria:
#   - log group /proto2/app (retenção de 7 dias), destino do driver awslogs e do log
#     do user data;
#   - launch template proto2-lt-app (t3.small unlimited, proto2-sg-app, proto2-app-role,
#     IMDSv2, sem key pair, monitoramento detalhado, user data
#     infra/ec2/user-data-app.sh);
#   - ASG proto2-asg-app (mínimo 1, máximo 3, public-a/b, proto2-tg-app, health check ELB);
#   - políticas de target tracking proto2-app-cpu-80 e proto2-app-mem-80;
#   - ações agendadas proto2-app-noite (0 instâncias) e proto2-app-manha (1), ADR-032.
#
# Pré-requisitos: rede (report 01), proto2-sg-app (report 13), proto2-app-role e
# /proto2/prod/* (report 12), proto2-tg-app (report 14) e o parâmetro
# /proto2/prod/IMAGE_TAG com um SHA publicado no GHCR que já contenha o
# docker-compose.app.yml (report 16, seção 2).
# Tudo é buscado pelo nome. Script linear (ARQUITETURA.md §10.5): recria o grupo numa
# conta limpa e aborta se o launch template ou o ASG já existirem.
#
# Atenção: a primeira instância aplica as migrações pendentes no RDS. Pare a proto1-app
# antes (ARQUITETURA.md §9.5).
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

SG_APP_NAME="${PROJECT}-sg-app"
INSTANCE_PROFILE_NAME="${PROJECT}-app-role"
TG_NAME="${PROJECT}-tg-app"
LT_NAME="${PROJECT}-lt-app"
ASG_NAME="${PROJECT}-asg-app"
INSTANCE_NAME="${PROJECT}-app"
LOG_GROUP="/${PROJECT}/app"
POLICY_CPU="${PROJECT}-app-cpu-80"
POLICY_MEM="${PROJECT}-app-mem-80"
ACTION_NIGHT="${PROJECT}-app-noite"
ACTION_MORNING="${PROJECT}-app-manha"
CDN_COMMENT="${PROJECT}-cdn"
IMAGE_TAG_PARAM="/${PROJECT}/prod/IMAGE_TAG"

# ARQUITETURA.md §8.17 e ADR-028
INSTANCE_TYPE="t3.small"         # 2 vCPU e 2 GB
CPU_CREDITS="unlimited"          # sem isso, sem créditos a CPU nunca chega a 80%
ROOT_VOLUME_GB=20
MIN_SIZE=1
MAX_SIZE=3
TARGET_PERCENT=80                # CPU e memória (ERS)
LOG_RETENTION_DAYS=7
WARMUP_SECONDS=300               # boot + Docker + pull das imagens + migrações
WAIT_MINUTES=10                  # espera pela primeira instância saudável
# A AMI é resolvida pelo launch template a cada instância nova (sempre a mais recente)
AMI_PARAMETER="/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
USER_DATA_FILE="${SCRIPT_DIR}/../ec2/user-data-app.sh"
# Métrica publicada pelo CloudWatch Agent (infra/ec2/cloudwatch-agent.json)
MEM_NAMESPACE="CWAgent"
MEM_METRIC="mem_used_percent"

GITHUB_REPO="vickminari/aws-prototype"
COMPOSE_FILE="docker-compose.app.yml"

# Ações agendadas (ADR-032), no horário de Brasília
NIGHTLY_SCHEDULE="${NIGHTLY_SCHEDULE:-1}"
STOP_HOUR="${STOP_HOUR:-0}"
START_HOUR="${START_HOUR:-7}"
SCHEDULE_TIME_ZONE="America/Sao_Paulo"

[ -f "${USER_DATA_FILE}" ] || fail "User data não encontrado em ${USER_DATA_FILE}."
case "${STOP_HOUR}${START_HOUR}" in
  *[!0-9]*) fail "STOP_HOUR e START_HOUR devem ser horas inteiras de 0 a 23." ;;
esac
# 10#: "08" e "09" seriam lidos como octal inválido
STOP_HOUR=$((10#${STOP_HOUR}))
START_HOUR=$((10#${START_HOUR}))
[ "${STOP_HOUR}" -le 23 ] && [ "${START_HOUR}" -le 23 ] \
  || fail "STOP_HOUR e START_HOUR devem ser horas inteiras de 0 a 23."

# Confere, sem login, se a imagem tem a tag no GHCR (os pacotes são públicos, ADR-007).
ghcr_has_tag() {
  local image="$1" tag="$2" token
  token="$(curl -fsS "https://ghcr.io/token?scope=repository:${image}:pull" \
    | sed -n 's/.*"token":"\([^"]*\)".*/\1/p')" || return 1
  [ -n "${token}" ] || return 1
  curl -fsS -o /dev/null \
    -H "Authorization: Bearer ${token}" \
    -H "Accept: application/vnd.oci.image.index.v1+json" \
    -H "Accept: application/vnd.docker.distribution.manifest.list.v2+json" \
    -H "Accept: application/vnd.oci.image.manifest.v1+json" \
    -H "Accept: application/vnd.docker.distribution.manifest.v2+json" \
    "https://ghcr.io/v2/${image}/manifests/${tag}"
}

# ---------------------------------------------------------------------------
# 0. Recursos dos reports anteriores, versão a implantar e proteção contra execução dupla
# ---------------------------------------------------------------------------
log "0/7 Localizando rede, SG, role, target group e IMAGE_TAG"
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

SG_APP_ID="$(aws ec2 describe-security-groups \
  --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=${SG_APP_NAME}" \
  --query 'SecurityGroups[0].GroupId' --output text)"
[ "${SG_APP_ID}" != "None" ] || fail "${SG_APP_NAME} não encontrado (report 13)."

# Sem AmazonSSMManagedInstanceCore não há Session Manager, e a instância não tem SSH.
# Sem CloudWatchAgentServerPolicy não há métrica de memória nem logs no CloudWatch.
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

TG_ARN="$(aws elbv2 describe-target-groups --names "${TG_NAME}" \
  --query 'TargetGroups[0].TargetGroupArn' --output text 2>/dev/null)" \
  || fail "Target group ${TG_NAME} não encontrado (report 14)."

# Sem IMAGE_TAG o user data não sabe qual versão subir e a instância nunca fica saudável
IMAGE_TAG_VALUE="$(aws ssm get-parameter --name "${IMAGE_TAG_PARAM}" \
  --with-decryption --query 'Parameter.Value' --output text 2>/dev/null)" \
  || fail "${IMAGE_TAG_PARAM} não existe. Veja a seção 2 do report 16."
[[ "${IMAGE_TAG_VALUE}" =~ ^[0-9a-f]{40}$ ]] \
  || fail "${IMAGE_TAG_PARAM} deve ser o SHA completo (40 caracteres) de um commit."

# O user data faz checkout desse SHA e baixa as imagens com a mesma tag. Conferir aqui
# evita um grupo que cria e encerra instâncias em laço por causa de um SHA errado.
for image in api web; do
  ghcr_has_tag "${GITHUB_REPO}-${image}" "${IMAGE_TAG_VALUE}" \
    || fail "Não há imagem ${image} com a tag ${IMAGE_TAG_VALUE} no GHCR (report 16, seção 2)."
done
curl -fsS -o /dev/null \
  "https://raw.githubusercontent.com/${GITHUB_REPO}/${IMAGE_TAG_VALUE}/${COMPOSE_FILE}" \
  || fail "O commit ${IMAGE_TAG_VALUE} não contém o ${COMPOSE_FILE} (report 16, seção 2)."

if aws ec2 describe-launch-templates --launch-template-names "${LT_NAME}" >/dev/null 2>&1; then
  fail "Já existe o launch template ${LT_NAME}. Veja a seção 11 do report 16 antes de rodar de novo."
fi
EXISTING_ASG="$(aws autoscaling describe-auto-scaling-groups \
  --auto-scaling-group-names "${ASG_NAME}" \
  --query 'length(AutoScalingGroups)' --output text)"
[ "${EXISTING_ASG}" = "0" ] \
  || fail "Já existe o ASG ${ASG_NAME}. Veja a seção 11 do report 16 antes de rodar de novo."

save_output VPC_ID "${VPC_ID}"
save_output SUBNET_PUBLIC_A_ID "${SUBNET_PUBLIC_A_ID}"
save_output SUBNET_PUBLIC_B_ID "${SUBNET_PUBLIC_B_ID}"
save_output SG_APP_ID "${SG_APP_ID}"
save_output TG_APP_ARN "${TG_ARN}"
printf 'Região: %s · IMAGE_TAG: %s · Owner: %s\n' \
  "${AWS_REGION}" "${IMAGE_TAG_VALUE}" "${OWNER}"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

# ---------------------------------------------------------------------------
# 1. Log group dos containers e do user data. As instâncias são efêmeras: sem o
#    CloudWatch Logs, o log some quando o ASG encerra a instância (ARQ §8.19).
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
# 2. Launch template proto2-lt-app
#    - AMI por "resolve:ssm": cada instância nova usa o Amazon Linux 2023 mais recente.
#    - t3.small com créditos de CPU "unlimited": em "standard", sem créditos, a CPU fica
#      presa à linha de base (20%) e a política de 80% nunca dispararia (ADR-028).
#    - Sem key pair e sem porta 22: acesso só pelo Session Manager.
#    - IMDSv2 obrigatório com hop limit 2: a API roda em container e precisa das
#      credenciais da role para S3, SQS e CloudWatch Logs (ADR-013).
#    - Disco gp3 de 20 GB criptografado, apagado com a instância.
#    - Monitoramento detalhado: CPU a cada 1 min. No básico (5 min), a política de CPU
#      levaria mais de 5 min para reagir, e o RNF-05 pede o gatilho em 3 min.
#    - Tags de instância e volume: o ASG cria as instâncias a partir daqui.
# ---------------------------------------------------------------------------
log "2/7 Launch template ${LT_NAME} (${INSTANCE_TYPE}, CPU ${CPU_CREDITS})"
# tr: o base64 do GNU quebra a linha a cada 76 caracteres, e o JSON não aceita quebras
USER_DATA_B64="$(base64 < "${USER_DATA_FILE}" | tr -d '\n')"
resource_tags() {
  printf '[{"Key":"Name","Value":"%s"},{"Key":"Project","Value":"%s"},{"Key":"Owner","Value":"%s"}]' \
    "$1" "${PROJECT}" "${OWNER}"
}
cat > "${TMP_DIR}/lt-data.json" <<EOF
{
  "ImageId": "resolve:ssm:${AMI_PARAMETER}",
  "InstanceType": "${INSTANCE_TYPE}",
  "CreditSpecification": {"CpuCredits": "${CPU_CREDITS}"},
  "Monitoring": {"Enabled": true},
  "IamInstanceProfile": {"Name": "${INSTANCE_PROFILE_NAME}"},
  "SecurityGroupIds": ["${SG_APP_ID}"],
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
  --version-description "App: t3.small unlimited, AL2023, user-data-app.sh (#85)" \
  --launch-template-data "file://${TMP_DIR}/lt-data.json" \
  --tag-specifications "$(tag_spec launch-template "${LT_NAME}")" \
  --query 'LaunchTemplate.LaunchTemplateId' --output text)"
save_output LT_APP_ID "${LT_ID}"

# ---------------------------------------------------------------------------
# 3. ASG proto2-asg-app
#    - Mínimo 1, máximo 3: sempre uma instância atendendo; 3 limita o custo e as
#      conexões ao RDS (ADR-027).
#    - Duas AZs (public-a/b): a VPC não tem NAT, e a instância precisa de IP público
#      para sair até o GHCR, o SSM e o S3 (ADR-026). A entrada é só do ALB (SG).
#    - Target group: o ASG registra e remove as instâncias do proto2-tg-app sozinho.
#    - Health check ELB: vale o /api/health/live do ALB, não só "a máquina está ligada".
#      O grace de 300 s cobre o boot, o pull das imagens e as migrações.
#    - $Latest: uma versão nova do launch template vale para as próximas instâncias.
#    - Métricas do grupo a cada 1 min, sem custo: são o gráfico do teste de escala.
# ---------------------------------------------------------------------------
log "3/7 Auto Scaling group ${ASG_NAME} (mínimo ${MIN_SIZE}, máximo ${MAX_SIZE})"
aws autoscaling create-auto-scaling-group \
  --auto-scaling-group-name "${ASG_NAME}" \
  --launch-template "LaunchTemplateId=${LT_ID},Version=\$Latest" \
  --min-size "${MIN_SIZE}" --max-size "${MAX_SIZE}" --desired-capacity "${MIN_SIZE}" \
  --vpc-zone-identifier "${SUBNET_PUBLIC_A_ID},${SUBNET_PUBLIC_B_ID}" \
  --target-group-arns "${TG_ARN}" \
  --health-check-type ELB --health-check-grace-period "${WARMUP_SECONDS}" \
  --default-instance-warmup "${WARMUP_SECONDS}" \
  --tags "Key=Project,Value=${PROJECT},PropagateAtLaunch=false" \
  "Key=Owner,Value=${OWNER},PropagateAtLaunch=false"
aws autoscaling enable-metrics-collection \
  --auto-scaling-group-name "${ASG_NAME}" --granularity 1Minute

# ---------------------------------------------------------------------------
# 4. Políticas de target tracking: o Auto Scaling cria os alarmes e ajusta o número de
#    instâncias para manter a média do grupo perto do alvo. Com duas políticas, o
#    scale-out acontece se qualquer uma pedir; o scale-in, só quando as duas permitem.
#    - CPU: métrica pronta do grupo (ASGAverageCPUUtilization).
#    - Memória: a AWS não mede RAM; a métrica vem do CloudWatch Agent, publicada com a
#      dimensão AutoScalingGroupName, e a média é a do grupo.
# ---------------------------------------------------------------------------
log "4/7 Políticas ${POLICY_CPU} e ${POLICY_MEM} (alvo ${TARGET_PERCENT}%)"
cat > "${TMP_DIR}/policy-cpu.json" <<EOF
{
  "PredefinedMetricSpecification": {"PredefinedMetricType": "ASGAverageCPUUtilization"},
  "TargetValue": ${TARGET_PERCENT}.0
}
EOF
cat > "${TMP_DIR}/policy-mem.json" <<EOF
{
  "CustomizedMetricSpecification": {
    "MetricName": "${MEM_METRIC}",
    "Namespace": "${MEM_NAMESPACE}",
    "Dimensions": [{"Name": "AutoScalingGroupName", "Value": "${ASG_NAME}"}],
    "Statistic": "Average"
  },
  "TargetValue": ${TARGET_PERCENT}.0
}
EOF
aws autoscaling put-scaling-policy \
  --auto-scaling-group-name "${ASG_NAME}" \
  --policy-name "${POLICY_CPU}" \
  --policy-type TargetTrackingScaling \
  --target-tracking-configuration "file://${TMP_DIR}/policy-cpu.json" >/dev/null
aws autoscaling put-scaling-policy \
  --auto-scaling-group-name "${ASG_NAME}" \
  --policy-name "${POLICY_MEM}" \
  --policy-type TargetTrackingScaling \
  --target-tracking-configuration "file://${TMP_DIR}/policy-mem.json" >/dev/null

# ---------------------------------------------------------------------------
# 5. Ações agendadas (ADR-032): 0 instâncias de madrugada e 1 de manhã, todos os dias.
#    O mínimo acompanha a desejada, senão o grupo voltaria a 1 sozinho. O máximo não
#    muda. Com o grupo em 0, a CloudFront responde 503 (o ALB sem alvos).
# ---------------------------------------------------------------------------
log "5/7 Ações agendadas (${SCHEDULE_TIME_ZONE})"
if [ "${NIGHTLY_SCHEDULE}" = "1" ]; then
  aws autoscaling put-scheduled-update-group-action \
    --auto-scaling-group-name "${ASG_NAME}" \
    --scheduled-action-name "${ACTION_NIGHT}" \
    --recurrence "0 ${STOP_HOUR} * * *" --time-zone "${SCHEDULE_TIME_ZONE}" \
    --min-size 0 --desired-capacity 0
  aws autoscaling put-scheduled-update-group-action \
    --auto-scaling-group-name "${ASG_NAME}" \
    --scheduled-action-name "${ACTION_MORNING}" \
    --recurrence "0 ${START_HOUR} * * *" --time-zone "${SCHEDULE_TIME_ZONE}" \
    --min-size "${MIN_SIZE}" --desired-capacity "${MIN_SIZE}"
  printf '    %s: 0 instâncias às %02d:00 · %s: %s instância às %02d:00\n' \
    "${ACTION_NIGHT}" "${STOP_HOUR}" "${ACTION_MORNING}" "${MIN_SIZE}" "${START_HOUR}"
else
  printf '    NIGHTLY_SCHEDULE=0: sem ações agendadas (comandos na seção 8 do report 16)\n'
fi

# ---------------------------------------------------------------------------
# 6. Primeira instância: boot, user data e health check do ALB (2 sucessos de 15 s)
# ---------------------------------------------------------------------------
log "6/7 Esperando a primeira instância ficar saudável no ${TG_NAME} (até ${WAIT_MINUTES} min)"
TARGET_STATES=""
for _ in $(seq 1 $((WAIT_MINUTES * 4))); do
  TARGET_STATES="$(aws elbv2 describe-target-health --target-group-arn "${TG_ARN}" \
    --query 'TargetHealthDescriptions[].TargetHealth.State' --output text)"
  # -w: "unhealthy" não conta como "healthy"
  if grep -qw healthy <<<"${TARGET_STATES}"; then
    break
  fi
  printf '    %s  %s\n' "$(date +%T)" "${TARGET_STATES:-nenhuma instância registrada ainda}"
  sleep 15
done
grep -qw healthy <<<"${TARGET_STATES}" \
  || fail "Nenhuma instância saudável em ${WAIT_MINUTES} min. O grupo continua criado: veja o log em ${LOG_GROUP} (stream user-data/<instância>) e a seção 10 do report 16."
printf '    Instância saudável no %s\n' "${TG_NAME}"

# ---------------------------------------------------------------------------
# 7. Verificação (colar no report 16, seção 7)
# ---------------------------------------------------------------------------
log "7/7 Verificação"
aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "${ASG_NAME}" \
  --query 'AutoScalingGroups[0].{Nome:AutoScalingGroupName,Min:MinSize,Max:MaxSize,Desejada:DesiredCapacity,HealthCheck:HealthCheckType,Grace:HealthCheckGracePeriod,LaunchTemplate:LaunchTemplate.LaunchTemplateName}' \
  --output table
aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "${ASG_NAME}" \
  --query 'AutoScalingGroups[0].Instances[].{Instancia:InstanceId,AZ:AvailabilityZone,Estado:LifecycleState,Saude:HealthStatus}' \
  --output table
aws elbv2 describe-target-health --target-group-arn "${TG_ARN}" \
  --query 'TargetHealthDescriptions[].{Alvo:Target.Id,Porta:Target.Port,Estado:TargetHealth.State}' \
  --output table
aws autoscaling describe-policies --auto-scaling-group-name "${ASG_NAME}" \
  --query 'ScalingPolicies[].{Politica:PolicyName,Tipo:PolicyType,Alvo:TargetTrackingConfiguration.TargetValue,Alarmes:length(Alarms)}' \
  --output table
aws autoscaling describe-scheduled-actions --auto-scaling-group-name "${ASG_NAME}" \
  --query 'ScheduledUpdateGroupActions[].{Acao:ScheduledActionName,Recorrencia:Recurrence,Fuso:TimeZone,Min:MinSize,Desejada:DesiredCapacity}' \
  --output table

# O endereço público é o da CloudFront (report 15); o ALB não responde de fora dela
CDN_DOMAIN="$(aws cloudfront list-distributions \
  --query "DistributionList.Items[?Comment=='${CDN_COMMENT}'].DomainName | [0]" --output text)"
if [ -n "${CDN_DOMAIN}" ] && [ "${CDN_DOMAIN}" != "None" ]; then
  HEALTH_URL="https://${CDN_DOMAIN}/api/health"
  HEALTH_CODE="$(curl -sS --max-time 15 -o "${TMP_DIR}/health.json" -w '%{http_code}' \
    "${HEALTH_URL}" || true)"
  printf '%s → HTTP %s %s\n' "${HEALTH_URL}" "${HEALTH_CODE}" \
    "$(cat "${TMP_DIR}/health.json" 2>/dev/null || true)"
  [ "${HEALTH_CODE}" = "200" ] \
    || printf '    Esperado 200 com {"status":"ok","db":"ok"}; veja a seção 10 do report 16.\n'
else
  printf '    Distribuição %s não encontrada (report 15): teste pelo navegador.\n' "${CDN_COMMENT}"
fi

log "Pronto. ${ASG_NAME} com ${MIN_SIZE} instância atrás do ${TG_NAME}"
cat <<'EOF'
Próximos passos (report 16, seção 7): abrir o endereço da CloudFront no navegador,
conferir a métrica CWAgent/mem_used_percent e fazer o teste de escala com stress-ng.
EOF
