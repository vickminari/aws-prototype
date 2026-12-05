#!/usr/bin/env bash
# Smoke test de uma imagem de produção (#107), rodado pelo images.yml antes de publicar no
# GHCR. O ci.yml testa o código com as versões do uv.lock; este script roda a imagem pronta,
# que é o que as instâncias baixam. Motivação: no #105, a API respondia 500 em todas as rotas
# dentro do container com o CI todo verde.
#
# Uso:   bash .github/scripts/smoke-test.sh <api|worker|web> <imagem>
# Local: docker build -t smoke-api --target api backend
#        bash .github/scripts/smoke-test.sh api smoke-api
#
# Nenhuma imagem precisa de banco, fila ou S3 aqui:
#   api    → RUN_MIGRATIONS=0 (sem Alembic); GET /api/health/live não consulta o banco
#   worker → fila em memória (padrão); espera "Worker pronto" e confere que o SIGTERM
#            do docker stop termina com código 0
#   web    → api apontando para 127.0.0.1, porque o Nginx não inicia sem resolver o host
#            do proxy_pass; GET / e nginx -t com a configuração ativa (o 40-https.sh só a
#            copia para o conf.d ao iniciar)
set -euo pipefail

KIND=${1:?uso: smoke-test.sh <api|worker|web> <imagem>}
IMAGE=${2:?uso: smoke-test.sh <api|worker|web> <imagem>}
TIMEOUT=60 # segundos para o container ficar pronto
NAME="smoke-${KIND}-$$"

cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

fail() {
  echo "::error::smoke test da imagem ${KIND} falhou: $*" >&2
  echo "--- log do container ---" >&2
  docker logs "$NAME" >&2 || true
  exit 1
}

running() { [ "$(docker inspect -f '{{.State.Running}}' "$NAME")" = true ]; }

# Endereço publicado no host (127.0.0.1:<porta aleatória>) para a porta do container
host_port() { docker port "$NAME" "$1/tcp" | head -n 1; }

# Espera a URL responder. Conexão recusada = ainda subindo; qualquer status que não seja
# 200 falha na hora, sem esperar o TIMEOUT (é o caso do 500 do #105). Define BODY.
wait_http_200() {
  local url=$1 out status i
  for ((i = 0; i < TIMEOUT; i++)); do
    running || fail "o container parou antes de responder em ${url}"
    out=$(curl -s --max-time 5 -w '\n%{http_code}' "$url" || true)
    status=${out##*$'\n'}
    BODY=${out%$'\n'*}
    if [ "$status" = 200 ]; then
      return 0
    elif [ "$status" != 000 ]; then
      fail "GET ${url} respondeu ${status}: ${BODY}"
    fi
    sleep 1
  done
  fail "GET ${url} não respondeu em ${TIMEOUT} s"
}

smoke_api() {
  docker run -d --name "$NAME" -e RUN_MIGRATIONS=0 -p 127.0.0.1::8000 "$IMAGE" >/dev/null
  wait_http_200 "http://$(host_port 8000)/api/health/live"
  [[ $BODY == *'"status":"ok"'* ]] || fail "corpo inesperado em /api/health/live: ${BODY}"
  echo "ok: GET /api/health/live → 200 ${BODY}"
}

smoke_worker() {
  local i code
  docker run -d --name "$NAME" "$IMAGE" >/dev/null
  for ((i = 0; i < TIMEOUT; i++)); do
    docker logs "$NAME" 2>&1 | grep -q "Worker pronto" && break
    running || fail "o worker parou antes de ficar pronto"
    sleep 1
  done
  ((i < TIMEOUT)) || fail "\"Worker pronto\" não apareceu no log em ${TIMEOUT} s"
  echo "ok: $(docker logs "$NAME" 2>&1 | grep -m 1 "Worker pronto")"

  # Sem FFmpeg o worker sobe, mas todo job de vídeo ou áudio falharia
  docker exec "$NAME" ffprobe -version >/dev/null || fail "ffprobe ausente na imagem"
  echo "ok: ffprobe presente"

  # SIGTERM (deploy, scale-in): o worker precisa sair sozinho, com código 0, antes do
  # SIGKILL do docker stop (que daria 137)
  docker stop -t 30 "$NAME" >/dev/null
  code=$(docker inspect -f '{{.State.ExitCode}}' "$NAME")
  [ "$code" = 0 ] || fail "docker stop terminou com código ${code} (esperado 0)"
  echo "ok: docker stop → código de saída 0"
}

smoke_web() {
  docker run -d --name "$NAME" --add-host api:127.0.0.1 -p 127.0.0.1::80 "$IMAGE" >/dev/null
  wait_http_200 "http://$(host_port 80)/"
  echo "ok: GET / → 200"
  docker exec "$NAME" nginx -t || fail "nginx -t falhou com a configuração ativa"
  echo "ok: nginx -t"
}

case "$KIND" in
  api) smoke_api ;;
  worker) smoke_worker ;;
  web) smoke_web ;;
  *)
    echo "tipo desconhecido: ${KIND} (use api, worker ou web)" >&2
    exit 2
    ;;
esac
echo "Smoke test da imagem ${KIND} (${IMAGE}) passou"
