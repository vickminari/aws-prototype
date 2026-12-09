#!/bin/bash
# User data das instâncias do ASG do app proto2-asg-app (report 16, issue #85 ·
# ARQUITETURA.md §8.17). Vai no launch template proto2-lt-app (16_asg_app.sh) e roda uma
# única vez, como root, no primeiro boot (cloud-init) de cada instância:
#   1. lê o ID da instância e a região no metadata (IMDSv2);
#   2. Docker + plugin Compose (nada é construído aqui: as imagens vêm prontas do GHCR);
#   3. lê o SHA em produção em /proto2/prod/IMAGE_TAG e faz checkout dele em /opt/proto2,
#      para o compose, o load-env.sh e o cloudwatch-agent.json serem os da mesma versão
#      das imagens;
#   4. CloudWatch Agent: memória para a política de escala e este log no CloudWatch;
#   5. gera o .env a partir de /proto2/prod/ (load-env.sh, com a role da instância);
#   6. docker compose -f docker-compose.app.yml pull && up -d --wait.
# Daí em diante o restart: unless-stopped do compose religa api e web se a instância
# reiniciar. A instância só recebe tráfego depois de passar no health check do ALB.
#
# Log: /var/log/proto2-user-data.log · Concluído: /var/lib/proto2/user-data.done
# No CloudWatch Logs: grupo /proto2/app, stream user-data/<id da instância> (o log
# continua lá depois que o ASG substitui uma instância que não ficou saudável).
# Pelo Session Manager: sudo tail -f /var/log/proto2-user-data.log
set -euxo pipefail
exec > >(tee -a /var/log/proto2-user-data.log) 2>&1

REPO_URL="https://github.com/vickminari/aws-prototype.git"
APP_DIR="/opt/proto2"
PLUGINS_DIR="/usr/local/lib/docker/cli-plugins"
COMPOSE_FILE="docker-compose.app.yml"
IMAGE_TAG_PARAM="/proto2/prod/IMAGE_TAG"
AGENT_CONFIG="infra/ec2/cloudwatch-agent.json"
AGENT_CTL="/opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl"

# 1. Instância e região pelo IMDSv2. A região vai para o AWS CLI (SSM) e o ID dá nome
#    aos log streams. set +x: o token do IMDS não vai para o log.
set +x
IMDS_TOKEN="$(curl -fsS -X PUT http://169.254.169.254/latest/api/token \
  -H 'X-aws-ec2-metadata-token-ttl-seconds: 300')"
imds() {
  curl -fsS -H "X-aws-ec2-metadata-token: ${IMDS_TOKEN}" \
    "http://169.254.169.254/latest/meta-data/$1"
}
INSTANCE_ID="$(imds instance-id)"
AWS_DEFAULT_REGION="$(imds placement/region)"
set -x
export INSTANCE_ID AWS_DEFAULT_REGION

# 2. Docker (repositório do AL2023) e git. O AWS CLI já vem na AMI.
dnf install -y docker git
systemctl enable --now docker

# O Compose não vem no pacote do AL2023. Buildx não é necessário: não há build na instância.
mkdir -p "${PLUGINS_DIR}"
curl -fsSL -o "${PLUGINS_DIR}/docker-compose" \
  "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64"
chmod +x "${PLUGINS_DIR}/docker-compose"

# 3. Versão: o SHA gravado em /proto2/prod/IMAGE_TAG pelo deploy (#87). Sem ele não há
#    imagem a baixar, e o user data para aqui (a instância não fica saudável; report 16).
IMAGE_TAG="$(aws ssm get-parameter --name "${IMAGE_TAG_PARAM}" --with-decryption \
  --query Parameter.Value --output text)"
[[ "${IMAGE_TAG}" =~ ^[0-9a-f]{40}$ ]] \
  || { echo "Erro: ${IMAGE_TAG_PARAM} deve ser o SHA completo de um commit" >&2; exit 1; }

# Repositório público, sem credencial. Só o compose, o load-env.sh e a configuração do
# CloudWatch Agent são usados.
if [ ! -d "${APP_DIR}/.git" ]; then
  git clone "${REPO_URL}" "${APP_DIR}"
fi
cd "${APP_DIR}"
git checkout --detach "${IMAGE_TAG}"
[ -f "${COMPOSE_FILE}" ] \
  || { echo "Erro: ${COMPOSE_FILE} não existe no commit ${IMAGE_TAG}" >&2; exit 1; }

# 4. CloudWatch Agent (ARQ §8.19): publica mem_used_percent com a dimensão
#    AutoScalingGroupName, que a política de escala por memória lê, e envia este log para
#    /proto2/app. Usa as credenciais da role (CloudWatchAgentServerPolicy).
#    Uma falha aqui não derruba o site: a aplicação sobe, só a escala por memória fica
#    sem dados (a por CPU não depende do agente).
start_cloudwatch_agent() {
  dnf install -y amazon-cloudwatch-agent \
    && "${AGENT_CTL}" -a fetch-config -m ec2 -s -c "file:${APP_DIR}/${AGENT_CONFIG}"
}
start_cloudwatch_agent \
  || echo "AVISO: o CloudWatch Agent não iniciou; sem métrica de memória nesta instância" >&2

# 5. Configuração de /proto2/prod/ → .env (permissão 600). Os valores não vão para o log.
PARAM_PATH=/proto2/prod/ bash ./infra/ec2/load-env.sh

# 6. Aplicação. --wait só retorna com api e web saudáveis; a API aplica as migrações
#    pendentes antes de abrir a porta (ADR-027). Em falha, os logs dos containers ficam
#    aqui e no CloudWatch.
docker compose -f "${COMPOSE_FILE}" pull
if ! docker compose -f "${COMPOSE_FILE}" up -d --wait --wait-timeout 240; then
  echo "Erro: api e web não ficaram saudáveis. Últimos logs:" >&2
  docker compose -f "${COMPOSE_FILE}" ps >&2 || true
  docker compose -f "${COMPOSE_FILE}" logs --tail 50 >&2 || true
  exit 1
fi

# Versões e estado, para conferir no log
docker --version
docker compose version
docker compose -f "${COMPOSE_FILE}" ps
curl -fsS http://127.0.0.1/api/health/live
echo

mkdir -p /var/lib/proto2
touch /var/lib/proto2/user-data.done
