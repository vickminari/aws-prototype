#!/bin/bash
# User data das instâncias do ASG de workers proto2-asg-worker (report 17, issue #86 ·
# ARQUITETURA.md §8.18). Vai no launch template proto2-lt-worker (17_asg_worker.sh) e
# roda uma única vez, como root, no primeiro boot (cloud-init) de cada instância:
#   1. Docker + plugin Compose (nada é construído aqui: a imagem vem pronta do GHCR);
#   2. clona o repositório público em /opt/proto2;
#   3. gera o .env a partir de /proto2/prod/ (load-env.sh, com a role da instância);
#   4. faz checkout do SHA de IMAGE_TAG, para o compose ser o da mesma versão da imagem;
#   5. docker compose -f docker-compose.worker.yml pull && up -d.
# Daí em diante o restart: unless-stopped do compose religa o worker se a instância reiniciar.
#
# Log: /var/log/proto2-user-data.log · Concluído: /var/lib/proto2/user-data.done
# Acompanhar pelo Session Manager: sudo tail -f /var/log/proto2-user-data.log
set -euxo pipefail
exec > >(tee -a /var/log/proto2-user-data.log) 2>&1

REPO_URL="https://github.com/vickminari/aws-prototype.git"
APP_DIR="/opt/proto2"
PLUGINS_DIR="/usr/local/lib/docker/cli-plugins"
COMPOSE_FILE="docker-compose.worker.yml"

# 1. Docker (repositório do AL2023) e git. O AWS CLI já vem na AMI (usado pelo load-env.sh).
dnf install -y docker git
systemctl enable --now docker

# O Compose não vem no pacote do AL2023. Buildx não é necessário: não há build na instância.
mkdir -p "${PLUGINS_DIR}"
curl -fsSL -o "${PLUGINS_DIR}/docker-compose" \
  "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64"
chmod +x "${PLUGINS_DIR}/docker-compose"

# 2. Código: só o compose e o load-env.sh são usados (repositório público, sem credencial)
if [ ! -d "${APP_DIR}/.git" ]; then
  git clone "${REPO_URL}" "${APP_DIR}"
fi
cd "${APP_DIR}"

# 3. Configuração de /proto2/prod/ → .env (permissão 600). Os valores não vão para o log.
PARAM_PATH=/proto2/prod/ bash ./infra/ec2/load-env.sh

# 4. Versão: o SHA gravado em /proto2/prod/IMAGE_TAG pelo deploy (#87). Sem ele não há
#    imagem a baixar, e o user data para aqui (a instância fica sem worker; ver report 17).
IMAGE_TAG="$(sed -n 's/^IMAGE_TAG=//p' .env)"
[ -n "${IMAGE_TAG}" ] || { echo "Erro: IMAGE_TAG ausente em /proto2/prod/" >&2; exit 1; }
git checkout --detach "${IMAGE_TAG}"
[ -f "${COMPOSE_FILE}" ] || { echo "Erro: ${COMPOSE_FILE} não existe no commit ${IMAGE_TAG}" >&2; exit 1; }

# 5. Worker. INSTANCE_ID (IMDSv2) dá nome ao log stream no CloudWatch (/proto2/worker).
#    set +x: o token do IMDS não vai para o log.
set +x
IMDS_TOKEN="$(curl -fsS -X PUT http://169.254.169.254/latest/api/token \
  -H 'X-aws-ec2-metadata-token-ttl-seconds: 300')"
INSTANCE_ID="$(curl -fsS -H "X-aws-ec2-metadata-token: ${IMDS_TOKEN}" \
  http://169.254.169.254/latest/meta-data/instance-id)"
set -x
export INSTANCE_ID
docker compose -f "${COMPOSE_FILE}" pull
docker compose -f "${COMPOSE_FILE}" up -d

# Versões e estado, para conferir no log
docker --version
docker compose version
docker compose -f "${COMPOSE_FILE}" ps

mkdir -p /var/lib/proto2
touch /var/lib/proto2/user-data.done
