#!/usr/bin/env bash
# Report 08 — Teardown das duas sprints (proto1 + proto2).
# Issue #26 · ARQUITETURA.md §8 · docs/aws/report_08_teardown.md
#
# Como rodar (AWS CloudShell, na raiz do repositório):
#   export OWNER=SeuNome
#   bash infra/scripts/99_teardown.sh                 # dry-run (padrão): só lista, não apaga nada
#   bash infra/scripts/99_teardown.sh --yes           # apaga, na ordem abaixo (exceto os budgets)
#   bash infra/scripts/99_teardown.sh --yes --budgets # idem, e apaga os budgets no fim
#
# O dry-run faz só chamadas de leitura: inventário por tag (Project=proto1, Project=proto2,
# PreviousProject) pela resourcegroupstaggingapi, recursos que essa API não lista (IAM,
# budgets, parâmetros) e o plano de exclusão resolvido nome a nome. Revisado o dry-run por
# outro membro (aceite da #26), o --yes apaga nesta ordem:
#    1. CloudFront: desabilita, espera a propagação e apaga (proto2-cdn e proto2-cdn-poc)
#    2. ASGs (com as instâncias, políticas e ações agendadas), launch templates e proto1-app
#    3. ALB e target group
#    4. SQS: fila e DLQ
#    5. RDS (sem snapshot final) e o DB subnet group
#    6. Buckets: esvazia e apaga
#    7. Security groups: primeiro as regras que cruzam grupos, depois os grupos
#    8. Endpoint S3, subnets, route tables, IGW e VPC
#    9. Parâmetros /proto1/* e /proto2/*
#   10. Roles e instance profiles; alarmes e log groups
#   11. Budgets (só com --budgets; ver report 08, seção 3)
# No fim, repete o inventário por tag e falha se ainda sobrar algum recurso.
#
# Cada passo procura o recurso antes de apagar: se o script parar no meio, basta rodar
# o --yes de novo, e o que já saiu é pulado.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=infra/scripts/00_env.sh
source "${SCRIPT_DIR}/00_env.sh"
# shellcheck source=infra/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

APPLY=0
DELETE_BUDGETS=0
for arg in "$@"; do
  case "${arg}" in
    --dry-run) APPLY=0 ;;
    --yes) APPLY=1 ;;
    --budgets) DELETE_BUDGETS=1 ;;
    -h|--help) sed -n '2,29p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) fail "Opção desconhecida: ${arg}. Use --dry-run, --yes ou --budgets." ;;
  esac
done

# ---------------------------------------------------------------------------
# Inventário (ARQUITETURA.md §8.1). Nomes fixos; o que tem ID gerado é procurado.
# ---------------------------------------------------------------------------
PROJECT_TAGS=(proto1 proto2)
CDN_PROJECT_TAGS="proto1 proto2"
ASGS=(proto2-asg-app proto2-asg-worker)
LAUNCH_TEMPLATES=(proto2-lt-app proto2-lt-worker)
LEGACY_INSTANCE_NAME="proto1-app"
ALB_NAME="proto2-alb"
TG_NAMES=(proto2-tg-app)
QUEUES=(proto2-media-jobs proto2-media-jobs-dlq)   # a fila antes da DLQ do redrive
DB_INSTANCE_ID="proto1-db"
DB_SUBNET_GROUP="proto1-db-subnets"
BUCKET_PREFIXES=(proto1-avatars- proto2-media-)
SG_NAMES=(proto2-sg-alb proto2-sg-app proto2-sg-worker proto1-sg-web proto1-sg-db)
VPC_NAME="proto1-vpc"
PARAM_PATHS=(/proto1 /proto2)
ROLES=(proto1-ec2-role proto2-app-role proto2-worker-role)
ALARMS=(proto2-worker-backlog-high proto2-worker-backlog-empty)
LOG_GROUP_PREFIXES=(/proto1 /proto2)
BUDGETS=(proto1-budget proto2-budget)

# ---------------------------------------------------------------------------
# Auxiliares
# ---------------------------------------------------------------------------
# Em dry-run, só mostra o comando; com --yes, executa.
run() {
  if [ "${APPLY}" -eq 1 ]; then
    printf '    $ %s\n' "$*"
    "$@"
  else
    # "retry N" é detalhe de execução; o dry-run mostra só o comando da AWS.
    if [ "$1" = "retry" ]; then shift 2; fi
    printf '    [dry-run] %s\n' "$*"
  fi
}

# Texto vazio ou "None" da AWS CLI vira lista vazia.
clean() {
  case "$1" in
    None|null) printf '' ;;
    *) printf '%s' "$1" ;;
  esac
}

step() {
  log "$1"
}

nothing() {
  printf '    (nada a apagar)\n'
}

# Repete um comando até dar certo: SGs e subnets ficam presos por alguns minutos
# às interfaces de rede do ALB e do RDS depois que eles somem.
retry() {
  local tries="$1"; shift
  local i
  for ((i = 1; i <= tries; i++)); do
    if "$@"; then
      return 0
    fi
    printf '    tentativa %d/%d falhou; nova tentativa em 20 s\n' "${i}" "${tries}"
    sleep 20
  done
  return 1
}

tagged_resources() {
  local region="$1"
  aws resourcegroupstaggingapi get-resources --region "${region}" \
    --tag-filters "Key=Project,Values=${PROJECT_TAGS[0]},${PROJECT_TAGS[1]}" \
    --query 'ResourceTagMappingList[].[ResourceARN, Tags[?Key==`Project`].Value | [0], Tags[?Key==`PreviousProject`].Value | [0], Tags[?Key==`Owner`].Value | [0]]' \
    --output text
}

# A CloudFront é global, e a API de tags só a lista na us-east-1, que a SCP da conta
# bloqueia (report 08, seção 10). As distribuições são lidas pela própria API da CloudFront.
# Saída no mesmo formato do tagged_resources: ARN, Project, PreviousProject, Owner.
cdn_tagged() {
  local arn tags project
  for arn in $(clean "$(aws cloudfront list-distributions --output text       --query 'DistributionList.Items[].ARN')"); do
    tags="$(aws cloudfront list-tags-for-resource --resource "${arn}" --output text \
      --query '[Tags.Items[?Key==`Project`].Value | [0], Tags.Items[?Key==`PreviousProject`].Value | [0], Tags.Items[?Key==`Owner`].Value | [0]]')"
    project="${tags%%$'\t'*}"
    case " ${CDN_PROJECT_TAGS} " in
      *" ${project} "*) printf '%s\t%s\n' "${arn}" "${tags}" ;;
    esac
  done
}

inventory() {
  local title="$1" out_file="$2"
  log "${title}"
  {
    tagged_resources "${AWS_REGION}"
    cdn_tagged
  } | sed 's/\tNone/\t-/g' | sort -u > "${out_file}"
  if [ -s "${out_file}" ]; then
    printf '    %-110s %-8s %-8s %s\n' "ARN" "Project" "Previous" "Owner"
    awk -F'\t' '{ printf "    %-110s %-8s %-8s %s\n", $1, $2, $3, $4 }' "${out_file}"
  else
    printf '    Nenhum recurso com Project=proto1 ou Project=proto2.\n'
  fi
  printf '    Total: %s\n' "$(grep -c . "${out_file}" || true)"
}

# ---------------------------------------------------------------------------
# 0. Ambiente e inventário
# ---------------------------------------------------------------------------
require_env
command -v jq >/dev/null 2>&1 || fail "jq não encontrado (o CloudShell já vem com ele)."
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

if [ "${APPLY}" -eq 1 ]; then
  log "MODO --yes: os recursos abaixo serão APAGADOS (conta ${ACCOUNT_ID}, ${AWS_REGION})"
  printf 'Owner: %s · budgets: %s\n' "${OWNER}" "$([ "${DELETE_BUDGETS}" -eq 1 ] && echo 'apagados no fim' || echo 'mantidos')"
  printf 'Interrompa com Ctrl+C nos próximos 15 s se não for isso.\n'
  sleep 15
else
  log "DRY-RUN: nada será apagado (conta ${ACCOUNT_ID}, ${AWS_REGION})"
fi

inventory "Inventário por tag antes do teardown" "${TMP_DIR}/before.tsv"

log "Recursos fora da API de tags (procurados pelo nome)"
for role in "${ROLES[@]}"; do
  if aws iam get-role --role-name "${role}" >/dev/null 2>&1; then
    printf '    IAM role %s\n' "${role}"
  fi
done
for prefix in "${PARAM_PATHS[@]}"; do
  count="$(aws ssm get-parameters-by-path --path "${prefix}" --recursive \
    --query 'Parameters[].Name' --output text | tr '\t' '\n' | grep -c '^/' || true)"
  printf '    Parâmetros em %s/: %s\n' "${prefix}" "${count}"
done
budgets="$(aws budgets describe-budgets --account-id "${ACCOUNT_ID}" \
  --query 'Budgets[].BudgetName' --output text 2>/dev/null || echo '(sem permissão para listar)')"
printf '    Budgets: %s\n' "$(clean "${budgets}")"
# Elastic IPs: com a tag do projeto ou associados a uma interface da proto1-vpc. Os
# segundos são guardados agora, porque a interface some com o recurso dono dela e o
# endereço fica alocado (e cobrando) sem nenhuma ligação com a VPC.
VPC_ID="$(clean "$(aws ec2 describe-vpcs --filters "Name=tag:Name,Values=${VPC_NAME}" \
  --query 'Vpcs[0].VpcId' --output text)")"
EIP_ALLOCS=()
while IFS=$'\t' read -r ip alloc eni project; do
  [ -n "${alloc}" ] || continue
  eni_vpc="-"; eni_desc="-"
  if [ "${eni}" != "None" ]; then
    read -r eni_vpc eni_desc <<< "$(aws ec2 describe-network-interfaces --network-interface-ids "${eni}" \
      --query 'NetworkInterfaces[0].[VpcId, Description]' --output text 2>/dev/null || echo '- -')"
  fi
  printf '    Elastic IP %s (%s): Project=%s, interface %s na %s (%s)\n' \
    "${ip}" "${alloc}" "${project}" "${eni}" "${eni_vpc}" "${eni_desc:--}"
  if [ "${project}" = "proto1" ] || [ "${project}" = "proto2" ] \
      || { [ -n "${VPC_ID}" ] && [ "${eni_vpc}" = "${VPC_ID}" ]; }; then
    EIP_ALLOCS+=("${alloc}")
  fi
done < <(aws ec2 describe-addresses --output text \
  --query 'Addresses[].[PublicIp, AllocationId, NetworkInterfaceId, Tags[?Key==`Project`].Value | [0]]' | grep -v '^None$' || true)
[ "${#EIP_ALLOCS[@]}" -eq 0 ] || printf '    Serão liberados no passo 8: %s\n' "${EIP_ALLOCS[*]}"

# ---------------------------------------------------------------------------
# 1. CloudFront: uma distribuição só pode ser apagada desabilitada e já propagada.
#    Vem primeiro porque é a porta de entrada: sem ela ninguém chega ao ALB.
# ---------------------------------------------------------------------------
step "1/11 CloudFront (desabilitar, esperar e apagar)"
DIST_IDS=()
while read -r dist_id dist_arn; do
  [ -n "${dist_id}" ] || continue
  project="$(aws cloudfront list-tags-for-resource --resource "${dist_arn}" \
    --query 'Tags.Items[?Key==`Project`].Value | [0]' --output text)"
  case " ${CDN_PROJECT_TAGS} " in
    *" ${project} "*) DIST_IDS+=("${dist_id}") ;;
  esac
done < <(aws cloudfront list-distributions --output text \
  --query 'DistributionList.Items[].[Id, ARN]' | grep -v '^None$' || true)

if [ "${#DIST_IDS[@]}" -eq 0 ]; then nothing; fi
for dist_id in "${DIST_IDS[@]}"; do
  aws cloudfront get-distribution --id "${dist_id}" --output json \
    --query 'Distribution.{c: DistributionConfig.Comment, e: DistributionConfig.Enabled, s: Status}' > "${TMP_DIR}/dist-state.json"
  comment="$(jq -r '.c // ""' "${TMP_DIR}/dist-state.json")"
  enabled="$(jq -r '.e' "${TMP_DIR}/dist-state.json")"
  status="$(jq -r '.s' "${TMP_DIR}/dist-state.json")"
  case "${enabled}" in
    true|false) ;;
    *) fail "Não foi possível ler o estado da distribuição ${dist_id}." ;;
  esac
  printf '    %s (%s): Enabled=%s, Status=%s\n' "${dist_id}" "${comment}" "${enabled}" "${status}"
  [ "${APPLY}" -eq 1 ] || { printf '    [dry-run] desabilitar, esperar Deployed e apagar %s\n' "${dist_id}"; continue; }

  if [ "${enabled}" = "true" ]; then
    aws cloudfront get-distribution-config --id "${dist_id}" > "${TMP_DIR}/dist.json"
    etag="$(jq -r '.ETag' "${TMP_DIR}/dist.json")"
    jq '.DistributionConfig | .Enabled = false' "${TMP_DIR}/dist.json" > "${TMP_DIR}/dist-off.json"
    # A configuração da proto2-cdn tem o segredo do header de origem: o arquivo
    # temporário é apagado ao sair e nada dele é impresso.
    chmod 600 "${TMP_DIR}/dist.json" "${TMP_DIR}/dist-off.json"
    aws cloudfront update-distribution --id "${dist_id}" --if-match "${etag}" \
      --distribution-config "file://${TMP_DIR}/dist-off.json" --query 'Distribution.Status' --output text
    rm -f "${TMP_DIR}/dist.json" "${TMP_DIR}/dist-off.json"
  fi
  printf '    Esperando %s ficar Deployed (de 5 a 15 minutos)\n' "${dist_id}"
  aws cloudfront wait distribution-deployed --id "${dist_id}"
  etag="$(aws cloudfront get-distribution --id "${dist_id}" --query ETag --output text)"
  run aws cloudfront delete-distribution --id "${dist_id}" --if-match "${etag}"
done

# ---------------------------------------------------------------------------
# 2. ASGs (o --force-delete encerra as instâncias; políticas, alarmes de target
#    tracking e ações agendadas saem junto), launch templates e a proto1-app.
#    Antes do ALB: o grupo do app está registrado no proto2-tg-app.
# ---------------------------------------------------------------------------
step "2/11 ASGs, launch templates e proto1-app"
ASG_FOUND=()
for asg in "${ASGS[@]}"; do
  count="$(aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "${asg}" \
    --query 'length(AutoScalingGroups)' --output text)"
  [ "${count}" = "0" ] && continue
  ASG_FOUND+=("${asg}")
  run aws autoscaling delete-auto-scaling-group --auto-scaling-group-name "${asg}" --force-delete
done
if [ "${APPLY}" -eq 1 ] && [ "${#ASG_FOUND[@]}" -gt 0 ]; then
  printf '    Esperando os grupos e as instâncias sumirem\n'
  for asg in "${ASG_FOUND[@]}"; do
    until [ "$(aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "${asg}" \
      --query 'length(AutoScalingGroups)' --output text)" = "0" ]; do
      sleep 15
    done
    printf '    %s apagado\n' "${asg}"
  done
fi

for lt in "${LAUNCH_TEMPLATES[@]}"; do
  if aws ec2 describe-launch-templates --launch-template-names "${lt}" >/dev/null 2>&1; then
    run aws ec2 delete-launch-template --launch-template-name "${lt}"
  fi
done

LEGACY_IDS="$(clean "$(aws ec2 describe-instances --output text \
  --filters "Name=tag:Name,Values=${LEGACY_INSTANCE_NAME}" \
            "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query 'Reservations[].Instances[].InstanceId')")"
if [ -n "${LEGACY_IDS}" ]; then
  # shellcheck disable=SC2086 # lista de IDs separada por espaço
  run aws ec2 terminate-instances --instance-ids ${LEGACY_IDS} --query 'TerminatingInstances[].[InstanceId,CurrentState.Name]' --output text
  if [ "${APPLY}" -eq 1 ]; then
    # shellcheck disable=SC2086
    aws ec2 wait instance-terminated --instance-ids ${LEGACY_IDS}
    printf '    %s encerrada\n' "${LEGACY_INSTANCE_NAME}"
  fi
fi

# Instâncias que sobraram com as tags do projeto (não deveria haver nenhuma).
[ "${APPLY}" -eq 0 ] || LEFT="$(clean "$(aws ec2 describe-instances --output text \
  --filters "Name=tag:Project,Values=proto1,proto2" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
  --query 'Reservations[].Instances[].[InstanceId, Tags[?Key==`Name`].Value | [0]]')")"
[ -z "${LEFT:-}" ] || printf '    Atenção, instâncias do projeto ainda ativas:\n%s\n' "${LEFT}"

# ---------------------------------------------------------------------------
# 3. ALB e target group (o target group só sai depois do listener que o usa).
# ---------------------------------------------------------------------------
step "3/11 ALB e target group"
ALB_ARN="$(clean "$(aws elbv2 describe-load-balancers --names "${ALB_NAME}" \
  --query 'LoadBalancers[0].LoadBalancerArn' --output text 2>/dev/null || true)")"
if [ -n "${ALB_ARN}" ]; then
  run aws elbv2 delete-load-balancer --load-balancer-arn "${ALB_ARN}"
  [ "${APPLY}" -eq 0 ] || aws elbv2 wait load-balancers-deleted --load-balancer-arns "${ALB_ARN}"
fi
for tg in "${TG_NAMES[@]}"; do
  TG_ARN="$(clean "$(aws elbv2 describe-target-groups --names "${tg}" \
    --query 'TargetGroups[0].TargetGroupArn' --output text 2>/dev/null || true)")"
  if [ -n "${TG_ARN}" ]; then
    run retry 6 aws elbv2 delete-target-group --target-group-arn "${TG_ARN}"
  fi
done
[ -n "${ALB_ARN}" ] || [ -n "${TG_ARN:-}" ] || nothing

# ---------------------------------------------------------------------------
# 4. SQS: depois dos workers e do app, que são os produtores e consumidores.
# ---------------------------------------------------------------------------
step "4/11 SQS (fila e DLQ)"
for queue in "${QUEUES[@]}"; do
  url="$(aws sqs get-queue-url --queue-name "${queue}" --query QueueUrl --output text 2>/dev/null || true)"
  if [ -n "$(clean "${url}")" ]; then
    run aws sqs delete-queue --queue-url "${url}"
  fi
done

# ---------------------------------------------------------------------------
# 5. RDS: sem snapshot final (o snapshot também cobra armazenamento; os dados são de
#    teste) e sem guardar os backups automáticos. O subnet group sai depois.
# ---------------------------------------------------------------------------
step "5/11 RDS e DB subnet group"
if aws rds describe-db-instances --db-instance-identifier "${DB_INSTANCE_ID}" >/dev/null 2>&1; then
  run aws rds delete-db-instance --db-instance-identifier "${DB_INSTANCE_ID}" \
    --skip-final-snapshot --delete-automated-backups --query 'DBInstance.DBInstanceStatus' --output text
  if [ "${APPLY}" -eq 1 ]; then
    printf '    Esperando o %s ser apagado (de 5 a 10 minutos)\n' "${DB_INSTANCE_ID}"
    aws rds wait db-instance-deleted --db-instance-identifier "${DB_INSTANCE_ID}"
  fi
fi
if aws rds describe-db-subnet-groups --db-subnet-group-name "${DB_SUBNET_GROUP}" >/dev/null 2>&1; then
  run aws rds delete-db-subnet-group --db-subnet-group-name "${DB_SUBNET_GROUP}"
fi
SNAPSHOTS="$(clean "$(aws rds describe-db-snapshots --snapshot-type manual \
  --query "DBSnapshots[?starts_with(DBSnapshotIdentifier, 'proto')].DBSnapshotIdentifier" --output text)")"
for snap in ${SNAPSHOTS}; do
  run aws rds delete-db-snapshot --db-snapshot-identifier "${snap}" --query 'DBSnapshot.Status' --output text
done

# ---------------------------------------------------------------------------
# 6. Buckets: o S3 só apaga bucket vazio. Versionamento desligado nos dois
#    (ARQUITETURA §8.7 e §8.11), então o rm recursivo basta.
# ---------------------------------------------------------------------------
step "6/11 Buckets (esvaziar e apagar)"
FOUND_BUCKET=0
for prefix in "${BUCKET_PREFIXES[@]}"; do
  for bucket in $(clean "$(aws s3api list-buckets --output text \
      --query "Buckets[?starts_with(Name, '${prefix}')].Name")"); do
    FOUND_BUCKET=1
    objects="$( { aws s3 ls "s3://${bucket}" --recursive --summarize || true; } | awk '/Total Objects/ {print $3}')"
    versioning="$(clean "$(aws s3api get-bucket-versioning --bucket "${bucket}" --query Status --output text)")"
    printf '    %s: %s objetos, versionamento %s\n' "${bucket}" "${objects:-0}" "${versioning:-nunca ligado}"
    [ -z "${versioning}" ] || fail "${bucket} tem versionamento ${versioning}: o rm não apaga as versões. Veja o report 08, seção 10."
    run aws s3 rm "s3://${bucket}" --recursive --only-show-errors
    run aws s3api delete-bucket --bucket "${bucket}"
  done
done
[ "${FOUND_BUCKET}" -eq 1 ] || nothing

# ---------------------------------------------------------------------------
# 7. Security groups. Os grupos se referenciam (sg-db ← sg-app/sg-worker,
#    sg-app ← sg-alb, sg-alb → sg-app): enquanto uma regra aponta para um grupo,
#    ele não pode ser apagado. Por isso, primeiro saem todas as regras, depois os
#    grupos. As interfaces do ALB e do RDS levam alguns minutos para sumir.
# ---------------------------------------------------------------------------
step "7/11 Security groups"
VPC_ID="$(clean "$(aws ec2 describe-vpcs --filters "Name=tag:Name,Values=${VPC_NAME}" \
  --query 'Vpcs[0].VpcId' --output text)")"
SG_IDS=()
if [ -n "${VPC_ID}" ]; then
  for sg in "${SG_NAMES[@]}"; do
    id="$(clean "$(aws ec2 describe-security-groups \
      --filters "Name=vpc-id,Values=${VPC_ID}" "Name=group-name,Values=${sg}" \
      --query 'SecurityGroups[0].GroupId' --output text)")"
    if [ -n "${id}" ]; then
      SG_IDS+=("${id}")
      printf '    %s = %s\n' "${sg}" "${id}"
    fi
  done
fi
if [ "${#SG_IDS[@]}" -eq 0 ]; then nothing; fi
for id in "${SG_IDS[@]}"; do
  ingress="$(clean "$(aws ec2 describe-security-group-rules --filters "Name=group-id,Values=${id}" \
    --query 'SecurityGroupRules[?!IsEgress].SecurityGroupRuleId' --output text)")"
  egress="$(clean "$(aws ec2 describe-security-group-rules --filters "Name=group-id,Values=${id}" \
    --query 'SecurityGroupRules[?IsEgress].SecurityGroupRuleId' --output text)")"
  # shellcheck disable=SC2086
  [ -z "${ingress}" ] || run aws ec2 revoke-security-group-ingress --group-id "${id}" --security-group-rule-ids ${ingress} --query Return --output text
  # shellcheck disable=SC2086
  [ -z "${egress}" ] || run aws ec2 revoke-security-group-egress --group-id "${id}" --security-group-rule-ids ${egress} --query Return --output text
done
for id in "${SG_IDS[@]}"; do
  run retry 15 aws ec2 delete-security-group --group-id "${id}"
done

# ---------------------------------------------------------------------------
# 8. Rede: endpoint S3, subnets, route tables (as não principais), IGW e VPC.
#    A route table principal, a NACL e o SG default saem junto com a VPC.
# ---------------------------------------------------------------------------
step "8/11 Endpoint S3, subnets, route tables, IGW e VPC"
if [ -z "${VPC_ID}" ]; then
  nothing
else
  printf '    VPC %s = %s\n' "${VPC_NAME}" "${VPC_ID}"
  ENIS="$(clean "$(aws ec2 describe-network-interfaces --filters "Name=vpc-id,Values=${VPC_ID}" \
    --query 'NetworkInterfaces[].[NetworkInterfaceId, InterfaceType, Description]' --output text)")"
  [ -z "${ENIS}" ] || printf '    Interfaces de rede ainda na VPC (somem com o ALB/RDS/instâncias):\n%s\n' "${ENIS}" | sed '2,$s/^/      /'

  # Elastic IPs guardados no inventário. Os da proto1-vpc estão nas interfaces do ALB
  # (dry-run de 15/12): o ALB os gerencia, e um disassociate seria recusado. Por isso o
  # script espera a interface sumir (o endereço se solta sozinho) e libera o que sobrar.
  for alloc in "${EIP_ALLOCS[@]}"; do
    if [ "${APPLY}" -eq 0 ]; then
      printf '    [dry-run] esperar %s se soltar da interface e liberá-lo (release-address)\n' "${alloc}"
      continue
    fi
    for ((i = 1; i <= 30; i++)); do
      assoc="$(aws ec2 describe-addresses --allocation-ids "${alloc}" \
        --query 'Addresses[0].AssociationId' --output text 2>/dev/null || echo gone)"
      [ "${assoc}" = "None" ] || [ "${assoc}" = "gone" ] && break
      printf '    %s ainda associado (%s); nova consulta em 20 s\n' "${alloc}" "${assoc}"
      sleep 20
    done
    case "${assoc}" in
      gone) printf '    %s já foi liberado pela AWS\n' "${alloc}" ;;
      None)
        if ! run aws ec2 release-address --allocation-id "${alloc}"; then
          # Só segue se a AWS liberou o endereço no meio-tempo.
          if aws ec2 describe-addresses --allocation-ids "${alloc}" >/dev/null 2>&1; then
            fail "Não foi possível liberar ${alloc}."
          fi
          printf '    %s foi liberado pela AWS durante a tentativa\n' "${alloc}"
        fi
        ;;
      *) fail "${alloc} continua associado a ${assoc} depois de 10 min. Veja o report 08, seção 10." ;;
    esac
  done

  for ep in $(clean "$(aws ec2 describe-vpc-endpoints --filters "Name=vpc-id,Values=${VPC_ID}" \
      --query 'VpcEndpoints[].VpcEndpointId' --output text)"); do
    run aws ec2 delete-vpc-endpoints --vpc-endpoint-ids "${ep}" --query 'Unsuccessful' --output text
  done
  for subnet in $(clean "$(aws ec2 describe-subnets --filters "Name=vpc-id,Values=${VPC_ID}" \
      --query 'Subnets[].SubnetId' --output text)"); do
    run retry 15 aws ec2 delete-subnet --subnet-id "${subnet}"
  done
  for rt in $(clean "$(aws ec2 describe-route-tables --filters "Name=vpc-id,Values=${VPC_ID}" \
      --query 'RouteTables[?!(Associations[?Main])].RouteTableId' --output text)"); do
    run aws ec2 delete-route-table --route-table-id "${rt}"
  done
  for igw in $(clean "$(aws ec2 describe-internet-gateways \
      --filters "Name=attachment.vpc-id,Values=${VPC_ID}" \
      --query 'InternetGateways[].InternetGatewayId' --output text)"); do
    run aws ec2 detach-internet-gateway --internet-gateway-id "${igw}" --vpc-id "${VPC_ID}"
    run aws ec2 delete-internet-gateway --internet-gateway-id "${igw}"
  done
  run retry 6 aws ec2 delete-vpc --vpc-id "${VPC_ID}"
fi


# ---------------------------------------------------------------------------
# 9. Parâmetros: depois de tudo o que os lê (instâncias e scripts).
#    O delete-parameters aceita até 10 nomes por chamada.
# ---------------------------------------------------------------------------
step "9/11 Parâmetros /proto1/* e /proto2/*"
for prefix in "${PARAM_PATHS[@]}"; do
  names=()
  while IFS= read -r name; do
    [ -n "${name}" ] && names+=("${name}")
  done < <(aws ssm get-parameters-by-path --path "${prefix}" --recursive \
    --query 'Parameters[].Name' --output text | tr '\t' '\n' | grep -v '^None$' || true)
  if [ "${#names[@]}" -eq 0 ]; then
    printf '    %s/: nenhum parâmetro\n' "${prefix}"
    continue
  fi
  for ((i = 0; i < ${#names[@]}; i += 10)); do
    run aws ssm delete-parameters --names "${names[@]:i:10}" --query 'InvalidParameters' --output text
  done
done

# ---------------------------------------------------------------------------
# 10. IAM (por último entre os recursos: as instâncias usavam as roles) e CloudWatch.
#     Uma role só sai sem instance profile, sem policies anexadas e sem inline.
# ---------------------------------------------------------------------------
step "10/11 Roles, instance profiles, alarmes e log groups"
for role in "${ROLES[@]}"; do
  aws iam get-role --role-name "${role}" >/dev/null 2>&1 || continue
  for profile in $(clean "$(aws iam list-instance-profiles-for-role --role-name "${role}" \
      --query 'InstanceProfiles[].InstanceProfileName' --output text)"); do
    run aws iam remove-role-from-instance-profile --instance-profile-name "${profile}" --role-name "${role}"
    run aws iam delete-instance-profile --instance-profile-name "${profile}"
  done
  for policy in $(clean "$(aws iam list-attached-role-policies --role-name "${role}" \
      --query 'AttachedPolicies[].PolicyArn' --output text)"); do
    run aws iam detach-role-policy --role-name "${role}" --policy-arn "${policy}"
  done
  for policy in $(clean "$(aws iam list-role-policies --role-name "${role}" \
      --query 'PolicyNames' --output text)"); do
    run aws iam delete-role-policy --role-name "${role}" --policy-name "${policy}"
  done
  run aws iam delete-role --role-name "${role}"
done
# Instance profile que tenha ficado sem role (execução interrompida).
for role in "${ROLES[@]}"; do
  if aws iam get-instance-profile --instance-profile-name "${role}" >/dev/null 2>&1 \
      && ! aws iam get-role --role-name "${role}" >/dev/null 2>&1; then
    run aws iam delete-instance-profile --instance-profile-name "${role}"
  fi
done

ALARMS_FOUND="$(clean "$(aws cloudwatch describe-alarms --alarm-names "${ALARMS[@]}" \
  --query 'MetricAlarms[].AlarmName' --output text)")"
# shellcheck disable=SC2086
[ -z "${ALARMS_FOUND}" ] || run aws cloudwatch delete-alarms --alarm-names ${ALARMS_FOUND}
# Alarmes de target tracking que o Auto Scaling não tenha apagado.
for alarm in $(clean "$(aws cloudwatch describe-alarms --alarm-name-prefix TargetTracking-proto2- \
    --query 'MetricAlarms[].AlarmName' --output text)"); do
  run aws cloudwatch delete-alarms --alarm-names "${alarm}"
done

for prefix in "${LOG_GROUP_PREFIXES[@]}"; do
  for group in $(clean "$(aws logs describe-log-groups --log-group-name-prefix "${prefix}/" \
      --query 'logGroups[].logGroupName' --output text)"); do
    run aws logs delete-log-group --log-group-name "${group}"
  done
done

# ---------------------------------------------------------------------------
# 11. Budgets por último: avisam por email se algo esquecido continuar cobrando.
#     Só com --budgets, depois da conferência de 48 h (report 08, seção 7.3).
#     Membros da Equipe não veem faturamento: pode ser preciso o proprietário.
# ---------------------------------------------------------------------------
step "11/11 Budgets"
if [ "${DELETE_BUDGETS}" -eq 0 ]; then
  printf '    Mantidos (%s). Rode com --yes --budgets depois da conferência de 48 h.\n' "${BUDGETS[*]}"
else
  for budget in "${BUDGETS[@]}"; do
    run aws budgets delete-budget --account-id "${ACCOUNT_ID}" --budget-name "${budget}" \
      || printf '    Não foi possível apagar %s: peça ao proprietário (Billing → Budgets).\n' "${budget}"
  done
fi

# ---------------------------------------------------------------------------
# Conferência final
# ---------------------------------------------------------------------------
if [ "${APPLY}" -eq 0 ]; then
  log "Fim do dry-run. Nada foi apagado."
  printf 'Depois da revisão por outro membro: bash infra/scripts/99_teardown.sh --yes\n'
  exit 0
fi

inventory "Inventário por tag depois do teardown" "${TMP_DIR}/after.tsv"
if [ -s "${TMP_DIR}/after.tsv" ]; then
  printf '\nAinda há recursos com as tags do projeto. A API de tags pode levar alguns\n'
  printf 'minutos para esquecer o que foi apagado: rode o dry-run de novo em 15 min.\n'
  printf 'Se continuarem, veja o report 08, seção 10.\n'
  exit 1
fi
log "Pronto: nenhum recurso com Project=proto1 ou Project=proto2 na conta."
