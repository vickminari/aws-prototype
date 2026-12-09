#!/usr/bin/env bash
# Report 18 — Deploy por instance refresh.
# Issue #87 · ARQUITETURA.md §9.4 · docs/aws/report_18_deploy_proto2.md
#
# Como rodar (AWS CloudShell, na raiz do repositório):
#   export OWNER=SeuNome
#   IMAGE_TAG=<sha completo do commit> bash infra/scripts/18_deploy.sh
# Rollback: o mesmo comando com o SHA anterior, que o script mostra no início.
# Opcional:
#   SKIP_MIGRATION_CHECK=1   pula a comparação de migrações no GitHub (ex.: API do GitHub
#                            fora do ar ou no limite de requisições); confira à mão antes
#
# Faz:
#   0. confere o SHA: 40 caracteres hexadecimais, imagens api, web e worker no GHCR, os
#      arquivos docker-compose.app.yml e docker-compose.worker.yml no commit, e que o
#      SHA em produção não tem migração que o novo não conhece (ARQUITETURA.md §9.4);
#      aborta se já houver instance refresh em andamento num dos grupos;
#   1. grava o SHA em /proto2/prod/IMAGE_TAG;
#   2. dispara o instance refresh no proto2-asg-app e no proto2-asg-worker (só nos grupos
#      com instâncias: num grupo em 0, a próxima instância já nasce com o SHA novo);
#   3. acompanha até terminar (até 30 min), com um curl por segundo em /api/health pela
#      CloudFront: a evidência de que o site não saiu do ar;
#   4. confere o /api/health no fim.
#
# O instance refresh usa MinHealthyPercentage=100 e MaxHealthyPercentage=200: o grupo
# lança a instância nova antes de encerrar a antiga e só a encerra depois que a nova passa
# no health check (no app, o do ALB) e no warm-up. Cada instância nova roda o user data,
# que lê o IMAGE_TAG, faz checkout desse SHA e sobe as imagens com essa tag.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PROJECT=proto2
# shellcheck source=infra/scripts/00_env.sh
source "${SCRIPT_DIR}/00_env.sh"
# shellcheck source=infra/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

require_env

NEW_TAG="${IMAGE_TAG:-}"
IMAGE_TAG_PARAM="/${PROJECT}/prod/IMAGE_TAG"
APP_ASG="${PROJECT}-asg-app"
WORKER_ASG="${PROJECT}-asg-worker"
CDN_COMMENT="${PROJECT}-cdn"
GITHUB_REPO="vickminari/aws-prototype"
IMAGES="api web worker"
COMPOSE_FILES="docker-compose.app.yml docker-compose.worker.yml"
MIGRATIONS_DIR="backend/alembic/versions/"
SKIP_MIGRATION_CHECK="${SKIP_MIGRATION_CHECK:-0}"
# Mesma configuração nos dois grupos: sobe a nova antes de tirar a antiga
REFRESH_PREFERENCES='{"MinHealthyPercentage":100,"MaxHealthyPercentage":200,"SkipMatching":false}'
WAIT_MINUTES=30
POLL_SECONDS=15

[[ "${NEW_TAG}" =~ ^[0-9a-f]{40}$ ]] \
  || fail "Informe o SHA completo (40 caracteres, minúsculas): IMAGE_TAG=<sha> bash infra/scripts/18_deploy.sh"

# Capacidade desejada do grupo; "None" se ele não existir
desired_capacity() {
  aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "$1" \
    --query 'AutoScalingGroups[0].DesiredCapacity' --output text
}

# Refreshes que ainda não terminaram (inclusive cancelando ou voltando)
refreshes_running() {
  aws autoscaling describe-instance-refreshes --auto-scaling-group-name "$1" \
    --query "InstanceRefreshes[?Status=='Pending' || Status=='InProgress' || Status=='Cancelling' || Status=='RollbackInProgress' || Status=='Baking'] | length(@)" \
    --output text
}

# ---------------------------------------------------------------------------
# 0. Versão nova, versão atual e estado dos grupos
# ---------------------------------------------------------------------------
log "0/4 Conferindo o SHA ${NEW_TAG}"
for image in ${IMAGES}; do
  ghcr_has_tag "${GITHUB_REPO}-${image}" "${NEW_TAG}" \
    || fail "Não há imagem ${image} com a tag ${NEW_TAG} no GHCR. O workflow Images desse commit terminou (GitHub → Actions)?"
done
printf '    Imagens api, web e worker publicadas no GHCR\n'
for file in ${COMPOSE_FILES}; do
  commit_has_file "${GITHUB_REPO}" "${NEW_TAG}" "${file}" \
    || fail "O commit ${NEW_TAG} não contém o ${file}: as instâncias não teriam o que subir."
done
printf '    %s presentes no commit\n' "${COMPOSE_FILES// / e }"

CURRENT_TAG="$(aws ssm get-parameter --name "${IMAGE_TAG_PARAM}" --with-decryption \
  --query Parameter.Value --output text 2>/dev/null || true)"
printf '    Em produção: %s\n' "${CURRENT_TAG:-(parâmetro ainda não existe)}"

# Regra de migração (ARQ §9.4): o Alembic de um SHA que não conhece a revisão aplicada no
# RDS falha ao subir, e a instância nova nunca fica saudável. A comparação do GitHub
# (base = novo, head = atual) lista os commits do atual que o novo não tem e os arquivos
# que eles mudaram; uma migração entre eles torna o deploy impossível.
if [ -n "${CURRENT_TAG}" ] && [ "${CURRENT_TAG}" != "${NEW_TAG}" ]; then
  if [ "${SKIP_MIGRATION_CHECK}" = "1" ]; then
    printf '    SKIP_MIGRATION_CHECK=1: comparação de migrações pulada\n'
  else
    COMPARE_JSON="$(curl -fsS -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/${GITHUB_REPO}/compare/${NEW_TAG}...${CURRENT_TAG}")" \
      || fail "Não foi possível comparar os commits no GitHub. Confira as migrações à mão e rode de novo com SKIP_MIGRATION_CHECK=1."
    COMPARE_RESULT="$(MIGRATIONS_DIR="${MIGRATIONS_DIR}" python3 -c '
import json, os, sys
data = json.load(sys.stdin)
prefix = os.environ["MIGRATIONS_DIR"]
migrations = sorted(
    f["filename"].removeprefix(prefix)
    for f in data.get("files", [])
    if f["filename"].startswith(prefix) and f["filename"].endswith(".py")
    and f.get("status") != "removed"
)
print(data.get("ahead_by", 0))
print(" ".join(migrations))
' <<<"${COMPARE_JSON}")" || fail "Resposta inesperada da comparação do GitHub."
    BEHIND_BY="$(sed -n 1p <<<"${COMPARE_RESULT}")"
    MISSING_MIGRATIONS="$(sed -n 2p <<<"${COMPARE_RESULT}")"
    if [ "${BEHIND_BY}" = "0" ]; then
      printf '    O SHA novo contém o atual: deploy para a frente\n'
    elif [ -n "${MISSING_MIGRATIONS}" ]; then
      fail "O SHA em produção tem migrações que o novo não conhece (${MISSING_MIGRATIONS}). O Alembic do SHA novo falharia ao subir (ARQUITETURA.md §9.4). Use um SHA que contenha o atual."
    else
      printf '    O SHA novo não tem %s commit(s) do atual, mas nenhum deles traz migração: rollback seguro\n' "${BEHIND_BY}"
    fi
  fi
elif [ "${CURRENT_TAG}" = "${NEW_TAG}" ]; then
  printf '    Mesmo SHA em produção: o refresh só troca as instâncias pela mesma versão\n'
fi

APP_DESIRED="$(desired_capacity "${APP_ASG}")"
[ "${APP_DESIRED}" != "None" ] || fail "${APP_ASG} não encontrado (report 16)."
WORKER_DESIRED="$(desired_capacity "${WORKER_ASG}")"
for asg in "${APP_ASG}" "${WORKER_ASG}"; do
  [ "${asg}" = "${WORKER_ASG}" ] && [ "${WORKER_DESIRED}" = "None" ] && continue
  [ "$(refreshes_running "${asg}")" = "0" ] \
    || fail "Já existe um instance refresh em andamento no ${asg}. Espere terminar ou cancele (report 18, seção 10)."
done
printf '    %s: %s instância(s) · %s: %s\n' "${APP_ASG}" "${APP_DESIRED}" "${WORKER_ASG}" \
  "$([ "${WORKER_DESIRED}" = "None" ] && echo "não existe" || echo "${WORKER_DESIRED} instância(s)")"

CDN_DOMAIN="$(aws cloudfront list-distributions \
  --query "DistributionList.Items[?Comment=='${CDN_COMMENT}'].DomainName | [0]" --output text)"
[ -n "${CDN_DOMAIN}" ] && [ "${CDN_DOMAIN}" != "None" ] \
  || fail "Distribuição ${CDN_COMMENT} não encontrada (report 15)."
HEALTH_URL="https://${CDN_DOMAIN}/api/health"

TMP_DIR="$(mktemp -d)"
PROBE_PID=""
cleanup() {
  [ -n "${PROBE_PID}" ] && kill "${PROBE_PID}" 2>/dev/null || true
  rm -rf "${TMP_DIR}"
}
trap cleanup EXIT

# ---------------------------------------------------------------------------
# 1. Versão em produção. Daí em diante, toda instância nova (refresh ou scale-out) sobe
#    com este SHA.
# ---------------------------------------------------------------------------
log "1/4 Gravando ${IMAGE_TAG_PARAM}"
if [ -n "${CURRENT_TAG}" ]; then
  aws ssm put-parameter --name "${IMAGE_TAG_PARAM}" --value "${NEW_TAG}" --overwrite >/dev/null
else
  # SecureString, como os demais de /proto2/prod/ (ARQ §8.14)
  aws ssm put-parameter --name "${IMAGE_TAG_PARAM}" --value "${NEW_TAG}" --type SecureString \
    --tags "Key=Project,Value=${PROJECT}" "Key=Owner,Value=${OWNER}" >/dev/null
fi
printf '    %s = %s\n' "${IMAGE_TAG_PARAM}" "${NEW_TAG}"
if [ -n "${CURRENT_TAG}" ] && [ "${CURRENT_TAG}" != "${NEW_TAG}" ]; then
  printf '    Para voltar: IMAGE_TAG=%s bash infra/scripts/18_deploy.sh\n' "${CURRENT_TAG}"
fi

# ---------------------------------------------------------------------------
# 2. Instance refresh nos grupos com instâncias
# ---------------------------------------------------------------------------
log "2/4 Disparando o instance refresh"
REFRESH_ASGS=()
REFRESH_IDS=()
start_refresh() {
  local asg="$1" refresh_id
  refresh_id="$(aws autoscaling start-instance-refresh --auto-scaling-group-name "${asg}" \
    --strategy Rolling --preferences "${REFRESH_PREFERENCES}" \
    --query InstanceRefreshId --output text)" \
    || fail "Não foi possível iniciar o refresh no ${asg}. O ${IMAGE_TAG_PARAM} já está com o SHA novo; rode de novo depois de corrigir."
  REFRESH_ASGS+=("${asg}")
  REFRESH_IDS+=("${refresh_id}")
  printf '    %s: refresh %s\n' "${asg}" "${refresh_id}"
}
for pair in "${APP_ASG}:${APP_DESIRED}" "${WORKER_ASG}:${WORKER_DESIRED}"; do
  asg="${pair%%:*}" desired="${pair#*:}"
  case "${desired}" in
    None) printf '    %s não existe: nada a trocar\n' "${asg}" ;;
    0) printf '    %s em 0 instâncias: a próxima já nasce com o SHA novo\n' "${asg}" ;;
    *) start_refresh "${asg}" ;;
  esac
done

# ---------------------------------------------------------------------------
# 3. Acompanhamento. Em paralelo, um curl por segundo no /api/health pela CloudFront:
#    qualquer resposta diferente de 200 durante o refresh é indisponibilidade.
# ---------------------------------------------------------------------------
mkdir -p "${STATE_DIR}"
PROBE_LOG="${STATE_DIR}/deploy-${NEW_TAG:0:7}-disponibilidade.log"
: > "${PROBE_LOG}"
if [ "${#REFRESH_IDS[@]}" -gt 0 ]; then
  log "3/4 Acompanhando o refresh (até ${WAIT_MINUTES} min; disponibilidade em ${PROBE_LOG})"
  (
    while :; do
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "${HEALTH_URL}" || true)"
      printf '%s %s\n' "$(date -u +%T)" "${code:-000}" >> "${PROBE_LOG}"
      sleep 1
    done
  ) &
  PROBE_PID=$!

  FAILED=""
  LAST_SEEN=()   # último estado impresso de cada refresh, pelo índice
  pending=("${!REFRESH_IDS[@]}")
  for _ in $(seq 1 $((WAIT_MINUTES * 60 / POLL_SECONDS))); do
    still=()
    for i in "${pending[@]}"; do
      asg="${REFRESH_ASGS[$i]}" refresh_id="${REFRESH_IDS[$i]}"
      status="" percent=""
      read -r status percent < <(aws autoscaling describe-instance-refreshes \
        --auto-scaling-group-name "${asg}" --instance-refresh-ids "${refresh_id}" \
        --query 'InstanceRefreshes[0].[Status,PercentageComplete]' --output text) || true
      line="${status} ${percent}%"
      if [ "${LAST_SEEN[$i]:-}" != "${line}" ]; then
        printf '    %s  %s: %s\n' "$(date -u +%T)" "${asg}" "${line}"
        LAST_SEEN[$i]="${line}"
      fi
      case "${status}" in
        Successful) ;;
        Failed | Cancelled | RollbackSuccessful | RollbackFailed) FAILED="${FAILED} ${asg}(${status})" ;;
        *) still+=("${i}") ;;
      esac
    done
    [ "${#still[@]}" -eq 0 ] && break
    pending=("${still[@]}")
    sleep "${POLL_SECONDS}"
  done
  kill "${PROBE_PID}" 2>/dev/null || true
  wait "${PROBE_PID}" 2>/dev/null || true
  PROBE_PID=""

  TOTAL="$(wc -l < "${PROBE_LOG}" | tr -d ' ')"
  OK="$(grep -c ' 200$' "${PROBE_LOG}" || true)"
  printf '    Disponibilidade durante o refresh: %s de %s respostas com HTTP 200\n' "${OK}" "${TOTAL}"
  if [ "${OK}" != "${TOTAL}" ]; then
    printf '    Respostas diferentes de 200 (horário UTC e código):\n'
    grep -v ' 200$' "${PROBE_LOG}" | head -n 20 | sed 's/^/      /'
  fi

  [ -z "${FAILED}" ] \
    || fail "O refresh não terminou com sucesso:${FAILED}. Veja a seção 10 do report 18; para voltar, rode o script com o SHA anterior."
  [ "${#still[@]}" -eq 0 ] \
    || fail "O refresh passou de ${WAIT_MINUTES} min. Acompanhe com describe-instance-refreshes (report 18, seção 7)."
else
  log "3/4 Nenhum grupo com instâncias: nada a acompanhar"
fi

# ---------------------------------------------------------------------------
# 4. Verificação final (colar no report 18, seção 7)
# ---------------------------------------------------------------------------
log "4/4 Verificação"
HEALTH_CODE="$(curl -sS --max-time 15 -o "${TMP_DIR}/health.json" -w '%{http_code}' \
  "${HEALTH_URL}" || true)"
printf '%s → HTTP %s %s\n' "${HEALTH_URL}" "${HEALTH_CODE}" \
  "$(cat "${TMP_DIR}/health.json" 2>/dev/null || true)"
aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "${APP_ASG}" \
  --query 'AutoScalingGroups[0].Instances[].{Instancia:InstanceId,Estado:LifecycleState,Saude:HealthStatus}' \
  --output table
[ "${HEALTH_CODE}" = "200" ] \
  || fail "O /api/health não respondeu 200 depois do deploy. Veja a seção 10 do report 18."

log "Pronto. ${IMAGE_TAG_PARAM} = ${NEW_TAG}"
