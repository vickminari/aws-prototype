#!/usr/bin/env bash
# Report 15 — CloudFront com HTTPS, versão final na frente do proto2-alb.
# Issue #84 · ARQUITETURA.md §8.16 · docs/aws/report_15_cloudfront.md
#
# Como rodar (AWS CloudShell, na raiz do repositório):
#   export OWNER=SeuNome
#   bash infra/scripts/15_cloudfront.sh
#
# Cria a distribuição proto2-cdn a partir de infra/cloudfront/proto2-cdn.json:
#   - origem: DNS do proto2-alb, HTTP only, com o header X-Origin-Verify (segredo de
#     /proto2/infra/ORIGIN_VERIFY_SECRET, que o listener do ALB exige)
#   - /api/*: todos os métodos, CachingDisabled + AllViewerExceptHostHeader
#   - /assets/*: CachingOptimized
#   - padrão (SPA): CachingDisabled + AllViewerExceptHostHeader
#   - SecurityHeadersPolicy (HSTS e afins) em todos; redirect HTTP → HTTPS;
#     PriceClass_100; certificado padrão *.cloudfront.net; tags Name/Project/Owner
#
# Pré-requisitos: proto2-alb (report 14, #83) e o segredo de origem (report 12, #81).
# Script linear (ARQUITETURA.md §10.5). Aborta se alguma distribuição já usar o ALB
# como origem. O valor do segredo nunca é impresso: vai da Parameter Store direto para
# um arquivo temporário (permissão 600), apagado no fim.
#
# Depois dele, com o endereço que o script mostra (também em outputs.env, CDN_ORIGIN):
#   SUFIXO=<sufixo> CSRF_TRUSTED_ORIGINS=<CDN_ORIGIN> bash infra/scripts/12_iam_ssm.sh   (#81, report 12 §4.2)
#   SUFIXO=<sufixo> CLOUDFRONT_ORIGIN=<CDN_ORIGIN> bash infra/scripts/10_s3_media.sh       (#79, report 10)
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_TEMPLATE="${SCRIPT_DIR}/../cloudfront/proto2-cdn.json"
export PROJECT=proto2
# shellcheck source=infra/scripts/00_env.sh
source "${SCRIPT_DIR}/00_env.sh"
# shellcheck source=infra/scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

ALB_NAME="${PROJECT}-alb"
DIST_NAME="${PROJECT}-cdn"
ORIGIN_SECRET_PARAM="/proto2/infra/ORIGIN_VERIFY_SECRET"
HEALTH_PATH="/api/health/live"

[ -f "${CONFIG_TEMPLATE}" ] || fail "Configuração não encontrada: ${CONFIG_TEMPLATE}."

require_env

# Políticas gerenciadas da CloudFront, buscadas pelo nome (os IDs são da AWS).
managed_cache_policy() {
  aws cloudfront list-cache-policies --type managed \
    --query "CachePolicyList.Items[?CachePolicy.CachePolicyConfig.Name=='$1'].CachePolicy.Id | [0]" \
    --output text
}
managed_origin_request_policy() {
  aws cloudfront list-origin-request-policies --type managed \
    --query "OriginRequestPolicyList.Items[?OriginRequestPolicy.OriginRequestPolicyConfig.Name=='$1'].OriginRequestPolicy.Id | [0]" \
    --output text
}
managed_response_headers_policy() {
  aws cloudfront list-response-headers-policies --type managed \
    --query "ResponseHeadersPolicyList.Items[?ResponseHeadersPolicy.ResponseHeadersPolicyConfig.Name=='$1'].ResponseHeadersPolicy.Id | [0]" \
    --output text
}
require_id() {
  case "$2" in
    ''|None) fail "$1 não encontrada." ;;
  esac
}

# ---------------------------------------------------------------------------
# 0. ALB, segredo de origem e políticas gerenciadas
# ---------------------------------------------------------------------------
log "0/4 Localizando o ${ALB_NAME}, o segredo de origem e as políticas gerenciadas"
ALB_DNS="$(aws elbv2 describe-load-balancers --names "${ALB_NAME}" \
  --query 'LoadBalancers[0].DNSName' --output text 2>/dev/null)" \
  || fail "${ALB_NAME} não encontrado (report 14, #83)."
require_id "DNS do ${ALB_NAME}" "${ALB_DNS}"
printf '    ALB: %s\n' "${ALB_DNS}"

# Proteção contra execução dupla: uma segunda distribuição com o mesmo ALB criaria
# outro endereço público para a mesma aplicação (e outro CSRF_TRUSTED_ORIGINS).
EXISTING="$(aws cloudfront list-distributions \
  --query "DistributionList.Items[?Origins.Items[?DomainName=='${ALB_DNS}']].Id" \
  --output text)"
case "${EXISTING}" in
  ''|None) ;;
  *) fail "A distribuição ${EXISTING} já usa o ${ALB_NAME} como origem. Veja a seção 11 do report 15." ;;
esac

ORIGIN_SECRET="$(aws ssm get-parameter --name "${ORIGIN_SECRET_PARAM}" \
  --with-decryption --query Parameter.Value --output text 2>/dev/null)" \
  || fail "Não foi possível ler ${ORIGIN_SECRET_PARAM} (report 12, #81)."
# Mesmo formato conferido pelo 14_alb.sh: hexadecimal, no máximo 128 caracteres.
case "${ORIGIN_SECRET}" in
  ''|*[!0-9a-f]*) fail "${ORIGIN_SECRET_PARAM} deve ter somente caracteres hexadecimais." ;;
esac
[ "${#ORIGIN_SECRET}" -le 128 ] || fail "${ORIGIN_SECRET_PARAM} passa de 128 caracteres."
printf '    Segredo de origem: %s (valor não exibido)\n' "${ORIGIN_SECRET_PARAM}"

CACHING_DISABLED="$(managed_cache_policy Managed-CachingDisabled)"
require_id "Cache policy Managed-CachingDisabled" "${CACHING_DISABLED}"
CACHING_OPTIMIZED="$(managed_cache_policy Managed-CachingOptimized)"
require_id "Cache policy Managed-CachingOptimized" "${CACHING_OPTIMIZED}"
ALL_VIEWER_EXCEPT_HOST="$(managed_origin_request_policy Managed-AllViewerExceptHostHeader)"
require_id "Origin request policy Managed-AllViewerExceptHostHeader" "${ALL_VIEWER_EXCEPT_HOST}"
SECURITY_HEADERS="$(managed_response_headers_policy Managed-SecurityHeadersPolicy)"
require_id "Response headers policy Managed-SecurityHeadersPolicy" "${SECURITY_HEADERS}"
printf '    Políticas gerenciadas encontradas.\n'

printf 'Owner: %s\n' "${OWNER}"

# ---------------------------------------------------------------------------
# 1. Distribuição proto2-cdn
#    A configuração versionada é preenchida em memória; o arquivo temporário tem o
#    segredo e permissão 600, e é apagado ao sair.
# ---------------------------------------------------------------------------
log "1/4 Criando a distribuição ${DIST_NAME}"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT
CONFIG_FILE="${TMP_DIR}/proto2-cdn.json"

config="$(cat "${CONFIG_TEMPLATE}")"
config="${config//__CALLER_REFERENCE__/${DIST_NAME}-$(date -u +%Y%m%dT%H%M%SZ)}"
config="${config//__ALB_DNS__/${ALB_DNS}}"
config="${config//__CACHING_DISABLED__/${CACHING_DISABLED}}"
config="${config//__CACHING_OPTIMIZED__/${CACHING_OPTIMIZED}}"
config="${config//__ALL_VIEWER_EXCEPT_HOST__/${ALL_VIEWER_EXCEPT_HOST}}"
config="${config//__SECURITY_HEADERS__/${SECURITY_HEADERS}}"
config="${config//__OWNER__/${OWNER}}"
config="${config//__ORIGIN_SECRET__/${ORIGIN_SECRET}}"
(umask 077 && printf '%s\n' "${config}" > "${CONFIG_FILE}")
unset config ORIGIN_SECRET

CREATED="$(aws cloudfront create-distribution-with-tags \
  --distribution-config-with-tags "file://${CONFIG_FILE}" \
  --query 'Distribution.[Id,DomainName,ARN]' --output text)" \
  || fail "A criação da ${DIST_NAME} falhou; nada foi criado."
rm -f "${CONFIG_FILE}"
read -r CDN_ID CDN_DOMAIN CDN_ARN <<< "${CREATED}"
require_id "ID da ${DIST_NAME}" "${CDN_ID}"
save_output CDN_DISTRIBUTION_ID "${CDN_ID}"
save_output CDN_DISTRIBUTION_ARN "${CDN_ARN}"
save_output CDN_DOMAIN "${CDN_DOMAIN}"
save_output CDN_ORIGIN "https://${CDN_DOMAIN}"

# ---------------------------------------------------------------------------
# 2. Publicação nos pontos de presença (costuma levar de 5 a 15 minutos)
# ---------------------------------------------------------------------------
log "2/4 Esperando a ${DIST_NAME} ser publicada (de 5 a 15 minutos)"
aws cloudfront wait distribution-deployed --id "${CDN_ID}"
printf '    Publicada.\n'

# ---------------------------------------------------------------------------
# 3. Conferência da configuração, sem o valor do header
# ---------------------------------------------------------------------------
log "3/4 Configuração da ${DIST_NAME}"
aws cloudfront get-distribution --id "${CDN_ID}" --output table --query \
  'Distribution.{Id:Id,Dominio:DomainName,Status:Status,PriceClass:DistributionConfig.PriceClass,Comentario:DistributionConfig.Comment}'
aws cloudfront get-distribution --id "${CDN_ID}" --output table --query \
  'Distribution.DistributionConfig.Origins.Items[].{Origem:DomainName,Protocolo:CustomOriginConfig.OriginProtocolPolicy,Porta:CustomOriginConfig.HTTPPort,Headers:join(`,`, CustomHeaders.Items[].HeaderName)}'
aws cloudfront get-distribution --id "${CDN_ID}" --output table --query \
  'Distribution.DistributionConfig.DefaultCacheBehavior.{Caminho:`Default (*)`,Viewer:ViewerProtocolPolicy,Metodos:join(`,`, AllowedMethods.Items),Cache:CachePolicyId,OrigemReq:OriginRequestPolicyId,Headers:ResponseHeadersPolicyId}'
aws cloudfront get-distribution --id "${CDN_ID}" --output table --query \
  'Distribution.DistributionConfig.CacheBehaviors.Items[].{Caminho:PathPattern,Viewer:ViewerProtocolPolicy,Metodos:join(`,`, AllowedMethods.Items),Cache:CachePolicyId,OrigemReq:OriginRequestPolicyId,Headers:ResponseHeadersPolicyId}'
aws cloudfront list-tags-for-resource --resource "${CDN_ARN}" --output table

# ---------------------------------------------------------------------------
# 4. Caminho CloudFront → ALB
#    Sem instâncias no proto2-tg-app (#85), o ALB responde 503 depois de aceitar o
#    header: é o resultado esperado. 403 significa header recusado.
# ---------------------------------------------------------------------------
log "4/4 Testando https://${CDN_DOMAIN}${HEALTH_PATH}"
HEADERS_FILE="${TMP_DIR}/headers.txt"
STATUS="$(curl -s -m 20 -o /dev/null -D "${HEADERS_FILE}" -w '%{http_code}' \
  "https://${CDN_DOMAIN}${HEALTH_PATH}" || true)"
grep -i -E '^(x-cache|strict-transport-security|x-frame-options|x-content-type-options):' \
  "${HEADERS_FILE}" 2>/dev/null || true
case "${STATUS}" in
  200) printf '    HTTP 200: a aplicação respondeu pela CloudFront.\n' ;;
  503) printf '    HTTP 503: o ALB aceitou o header e não há instâncias no target group ainda (#85). Esperado.\n' ;;
  403) printf '    HTTP 403: o ALB recusou o header X-Origin-Verify. Confira o segredo.\n' ;;
  *) printf '    HTTP %s: inesperado; veja a seção 10 do report 15.\n' "${STATUS:-000}" ;;
esac
REDIRECT="$(curl -s -m 20 -o /dev/null -w '%{http_code} %{redirect_url}' "http://${CDN_DOMAIN}/" || true)"
printf '    http:// → %s\n' "${REDIRECT}"
DIRECT="$(curl -s -m 10 -o /dev/null -w '%{http_code}' "http://${ALB_DNS}${HEALTH_PATH}" || true)"
printf '    ALB direto, sem a CloudFront: HTTP %s (000 = timeout do SG, esperado)\n' "${DIRECT:-000}"

log "Pronto. Endereço público: https://${CDN_DOMAIN}"
printf 'Próximos passos (report 15, seção 4.2):\n'
printf '  SUFIXO=<sufixo> CSRF_TRUSTED_ORIGINS=https://%s bash infra/scripts/12_iam_ssm.sh\n' "${CDN_DOMAIN}"
printf '  SUFIXO=<sufixo> CLOUDFRONT_ORIGIN=https://%s bash infra/scripts/10_s3_media.sh\n' "${CDN_DOMAIN}"
