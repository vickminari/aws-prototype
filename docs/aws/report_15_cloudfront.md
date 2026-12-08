# Report 15 — CloudFront com HTTPS

| Campo | Valor |
|---|---|
| Responsável | Gabriel Lopes |
| Issue | #84 |
| Data | 2026-12-08 (etapa 1, PoC) |
| Projeto (AWS Settings) | `proto-tes` |
| Região | Global (CloudFront); Parameter Store e EC2 em `us-east-2` (Ohio) |
| Como foi criado | Console da AWS (seção 4) |
| Script relacionado | `infra/scripts/15_cloudfront.sh`, só da versão final (etapa 2, pendente) |

A issue é entregue em duas etapas, cada uma com um PR (como a #23 da sprint 1):

1. **PoC na frente da `proto1-app`** (este PR, `Refs #84`): valida cookies `__Host-` e CSRF pelo
   domínio da CloudFront antes de existir ALB com instâncias. **Concluída em 2026-12-08.**
2. **Versão final na frente do `proto2-alb`** (próximo PR, `Closes #84`): pendente. As seções
   marcadas com *(etapa 2)* serão completadas nele.

## 1. Objetivo

Dar HTTPS à aplicação da sprint 2 sem domínio próprio (ADR-020). Com o Auto Scaling, a
aplicação passa a ficar atrás de um ALB, e o HTTPS da sprint 1 (Let's Encrypt + sslip.io no
Elastic IP, ADR-012) deixa de funcionar: o ALB não tem IP fixo, e o desafio do Let's Encrypt
cairia em qualquer uma das instâncias. O certificado gratuito do ACM exigiria um domínio da
equipe, que não existe.

A CloudFront resolve isso com o certificado padrão `*.cloudfront.net`: o endereço público
passa a ser `https://<dist>.cloudfront.net`. Sem HTTPS, o cookie de sessão
`__Host-access_token` (que exige `Secure`) e o CSRF de produção não funcionariam.

A **PoC** existe para tirar esse risco cedo: provar, com a aplicação de verdade, que cadastro,
login, escrita com CSRF e logout funcionam pelo domínio da CloudFront. Se falhasse, o plano B
do ADR-020 era um domínio + ACM.

## 2. Pré-requisitos

- Report 09 (#63): CloudFront acessível no plano gratuito (`list-distributions` sem erro).
- PoC: a `proto1-app` no ar em `https://52-15-241-143.sslip.io` (report 07), com o parâmetro
  `/proto1/prod/CSRF_TRUSTED_ORIGINS` (report 05) e acesso pelo Session Manager (report 06).
- Versão final *(etapa 2)*: `proto2-alb` e `proto2-tg-app` (report 14, #83), segredo
  `/proto2/infra/ORIGIN_VERIFY_SECRET` (report 12, #81) e `proto2-sg-alb` com a prefix list da
  CloudFront (report 13, #82).

## 3. Decisões e configurações

### 3.1 PoC — `proto2-cdn-poc`

| Configuração | Valor | Por quê |
|---|---|---|
| Nome / tipo | `proto2-cdn-poc`, *Single website or app* | Recurso novo da sprint 2 (prefixo `proto2-`, ADR-019), mesmo servindo a proto1 |
| Cobrança | **Pay-as-you-go** | O report 09 estimou o custo por esse modelo (faixa grátis de 1 TB e 10 milhões de requisições por mês). Uma distribuição presa a um plano de preço fixo só pode ser apagada depois de cancelar o plano, o que complicaria o teardown |
| Domínio | nenhum (`dtc04jzwbvzxu.cloudfront.net`, certificado `*.cloudfront.net`) | Sem domínio próprio (ADR-020) |
| Origem | *Custom origin* `52-15-241-143.sslip.io`, **HTTPS only**, porta 443, TLS mínimo **1.2** | A proto1 só serve a aplicação por HTTPS (o HTTP redireciona para HTTPS) |
| Mutual TLS, custom header, Origin Shield | desligados | O Nginx da proto1 não pede certificado do cliente nem verifica header; o Origin Shield é uma camada de cache paga, sem uso quando a API e o `index.html` não vão para o cache. O header secreto é só da versão final |
| Tentativas / timeouts da origem | 3 tentativas; conexão 10 s; resposta **30 s**; keep-alive 5 s (padrões) | Resposta em 30 s é o valor da ARQ §8.16; a requisição mais lenta da proto1 (avatar de até 2 MB) fica bem abaixo |
| Tipo de IP / versão HTTP da origem | IPv4; HTTP/1.1 | O sslip.io resolve só para IPv4; HTTP/1.1 é o padrão mais compatível |
| WAF | **não habilitado** | Custo próprio (regras e requisições), fora do escopo da issue |
| Price class | **Use only North America and Europe** (`PriceClass_100`) | A mais barata. Acessos do Brasil são atendidos pelos pontos da América do Norte, com um pouco mais de latência, sem impacto no protótipo; a faixa grátis é a mesma |
| Tags | `Name=proto2-cdn-poc`, `Project=proto2`, `Owner=Gabriel` | ADR-019 |

**Comportamentos** (os mesmos da versão final, para a PoC testar a configuração que vai para
produção):

| Precedência | Caminho | Métodos | Cache policy | Origin request policy | Viewer protocol |
|---|---|---|---|---|---|
| 0 | `/api/*` | GET, HEAD, OPTIONS, PUT, POST, PATCH, DELETE | `CachingDisabled` | `AllViewerExceptHostHeader` | Redirect HTTP → HTTPS |
| 1 | `/assets/*` | GET, HEAD | `CachingOptimized` | — | Redirect HTTP → HTTPS |
| 2 | Default (`*`) | GET, HEAD | `CachingDisabled` | `AllViewerExceptHostHeader` | Redirect HTTP → HTTPS |

- **`/api/*` sem cache e com todos os métodos:** nenhuma resposta da API pode ser guardada (é
  por usuário), e a API usa POST, PATCH e DELETE. Cache de OPTIONS e gRPC desligados.
- **`/assets/*` com cache:** os arquivos do build do Vite têm um hash no nome, então um deploy
  gera nomes novos e o cache nunca serve um arquivo velho.
- **Padrão sem cache:** é o `index.html` e as rotas da SPA. Com cache, um deploy novo poderia
  continuar servindo um `index.html` que aponta para assets que não existem mais.
- **Sem response headers policy na PoC:** o Nginx da proto1 já envia HSTS
  (`max-age=86400`), `X-Content-Type-Options`, `X-Frame-Options` e `Referrer-Policy`. Na versão
  final, o HSTS passa para a CloudFront *(etapa 2)*.

### 3.2 Por que `AllViewerExceptHostHeader`

A origin request policy decide o que a CloudFront repassa à origem. A API precisa de
**cookies** (sessão), **query strings** (filtros e paginação) e dos cabeçalhos **`Origin`** e
**`X-CSRF-Token`** (CSRF); a `AllViewerExceptHostHeader` repassa tudo isso, **exceto o
`Host`**.

O `Host` não pode ser repassado porque, com ele, a CloudFront pediria à origem
`Host: dtc04jzwbvzxu.cloudfront.net` e validaria o certificado da origem contra esse nome. O
certificado da proto1 é de `52-15-241-143.sslip.io`, e a conexão falharia (502). Sem o `Host`
do navegador, a CloudFront usa o nome da origem. A API não depende do `Host`: o CSRF compara só
o `Origin` (ou o `Referer`), então a mesma política serve às duas etapas.

### 3.3 Impacto nos cookies `__Host-` e no CSRF

- **Cookies:** em produção a API usa o prefixo `__Host-` (`__Host-access_token`,
  `__Host-csrf_token`), que o navegador só aceita com `Secure`, `Path=/` e **sem** `Domain`.
  Sem `Domain`, o cookie fica preso ao endereço exato que o navegador vê, no caso o domínio
  da CloudFront. Por isso a sessão aberta pelo sslip não vale pela CloudFront e vice-versa
  (cada endereço tem o próprio login), e nenhuma configuração de cookie precisou mudar.
- **CSRF:** toda escrita (POST, PATCH, DELETE) só passa se o `Origin` estiver em
  `CSRF_TRUSTED_ORIGINS` **e** o token `X-CSRF-Token` for válido. O navegador envia
  `Origin: https://dtc04jzwbvzxu.cloudfront.net`, então esse endereço precisou entrar no
  parâmetro da proto1. O sslip continua na lista, para o acesso direto seguir funcionando.
- O parâmetro `/proto1/prod/CSRF_TRUSTED_ORIGINS` foi **modificado** nesta sprint, então
  recebeu `Project=proto2`, `PreviousProject=proto1` e `Owner=Gabriel` (ADR-019). A tag
  `PreviousOwner=Pedro` foi acrescentada para registrar quem o criou na sprint 1.

### 3.4 Versão final *(etapa 2)*

Configuração planejada na ARQ §8.16: origem `proto2-alb` por **HTTP** com o header secreto
`X-Origin-Verify`, os mesmos comportamentos, response headers policy com HSTS e o endereço
novo em `/proto2/prod/CSRF_TRUSTED_ORIGINS` e no CORS do bucket de mídia. A explicação do
header secreto e da prefix list entra nesta seção na etapa 2.

## 4. Passo a passo

### 4.1 PoC (2026-12-08)

**Criação da distribuição** (CloudFront → **Create distribution**, assistente em 5 passos):

1. **Get started:** *Distribution name* `proto2-cdn-poc`; *Distribution type* **Single website
   or app**; sem domínio do Route 53; tags `Name`, `Project=proto2`, `Owner=Gabriel`.
2. **Specify origin:** *Origin type* **Other**; *Origin* `52-15-241-143.sslip.io`, sem path.
   - *Customize origin settings*: **HTTPS only**, porta 443, *Minimum origin SSL protocol*
     **TLSv1.2**; mutual TLS, custom header e Origin Shield desligados; timeouts e tentativas no
     padrão; IPv4; HTTP/1.1.
   - *Customize cache settings* (comportamento padrão): **Redirect HTTP to HTTPS**, GET/HEAD,
     **CachingDisabled**, **AllViewerExceptHostHeader**, sem response headers policy.
3. **Enable security:** sem proteções (WAF desligado, sem *monitor mode*).
4. **Get TLS certificate:** nada a fazer, sem domínio próprio.
5. **Review and create:** *Billing* **Pay-as-you-go**; **Create distribution**.

**Ajustes depois da criação:**

6. **Behaviors → Create behavior** `/api/*` e `/assets/*`, com os valores da seção 3.1.
7. **General → Settings → Edit** → *Price class* **Use only North America and Europe**.
8. Espera até o *Last modified* sair de *Deploying*.

![proto2-cdn-poc publicada: domínio dtc04jzwbvzxu.cloudfront.net e price class North America and Europe](img/report_15_cloudfront_01_poc_geral.png)

![Origem 52-15-241-143.sslip.io com HTTPS only, porta 443 e TLSv1.2](img/report_15_cloudfront_02_poc_origem.png)

![Comportamentos /api/*, /assets/* e Default com as cache e origin request policies](img/report_15_cloudfront_03_poc_behaviors.png)

**Origem confiável no CSRF da proto1** (Systems Manager → Parameter Store):

9. `/proto1/prod/CSRF_TRUSTED_ORIGINS` → **Edit** → valor
   `https://52-15-241-143.sslip.io,https://dtc04jzwbvzxu.cloudfront.net` (versão 3; a 2 tinha
   um erro, seção 10). O tipo continuou `SecureString`.
10. **Tags:** `Project=proto2`, `PreviousProject=proto1`, `Owner=Gabriel` e
    `PreviousOwner=Pedro`.

![Parâmetro /proto1/prod/CSRF_TRUSTED_ORIGINS com os dois endereços, versão 3](img/report_15_cloudfront_04_poc_parametro.png)

![Tags do parâmetro modificado na sprint 2](img/report_15_cloudfront_05_poc_parametro_tags.png)

**Aplicação na `proto1-app` sem rebuild** (EC2 → `proto1-app` → **Connect → Session
Manager**). O `deploy.sh` **não** foi usado: a `main` ainda instala as dependências com
`pip install .`, e uma imagem reconstruída responderia 500 em todas as rotas (#105, ARQ §9.2).
Os comandos só regeneram o `.env` e recriam os containers com as imagens que já estão na EC2:

```bash
sudo -i
cd /opt/proto1
git log --oneline -1
bash ./infra/ec2/load-env.sh
grep CSRF_TRUSTED_ORIGINS .env
docker compose -f docker-compose.prod.yml up -d --no-build --wait
docker compose -f docker-compose.prod.yml ps
```

```text
33a8a81 (HEAD -> main, origin/main, origin/HEAD) Merge pull request #60 from vickminari/docs/25-readm
CSRF_TRUSTED_ORIGINS=https://52-15-241-143.sslip.io,https://dtc04jzwbvzxu.cloudfront.net
[+] up 3/3
 ✔ Container proto1-certbot-1 Healthy                                                    21.2s
 ✔ Container proto1-web-1     Healthy                                                    36.2s
 ✔ Container proto1-api-1     Healthy                                                    20.4s
NAME               IMAGE                     COMMAND                  SERVICE   CREATED          STATUS                    PORTS
proto1-api-1       proto1-api                "./entrypoint.sh"        api       56 seconds ago   Up 52 seconds (healthy)   8000/tcp
proto1-certbot-1   certbot/certbot:v5.10.0   "/bin/sh -c 'trap ex…"   certbot   3 weeks ago      Up 3 weeks                80/tcp, 443/tcp
proto1-web-1       proto1-web                "/docker-entrypoint.…"   web       3 weeks ago      Up 36 seconds (healthy)   0.0.0.0:80->80/tcp, [::]:80->80/tcp, 0.0.0.0:443->443/tcp, [::]:443->443/tcp
```

A `api` foi recriada com o `.env` novo; a `web` reiniciou junto (depende da `api`); o `certbot`
não mudou.

### 4.2 Versão final *(etapa 2)*

Pendente.

## 5. Equivalente via AWS CLI

A PoC é temporária (sai na troca da proto1 pela proto2, #87, e no teardown, #26) e foi feita só
pelo console. O `infra/scripts/15_cloudfront.sh`, com a configuração em JSON versionada, cria a
**versão final** e entra na etapa 2.

## 6. Recursos criados

| Recurso | Nome | ID / domínio | Tags |
|---|---|---|---|
| Distribuição CloudFront (PoC) | `proto2-cdn-poc` | `EKBEILLIVPB4U` · `dtc04jzwbvzxu.cloudfront.net`<br>`arn:aws:cloudfront::490711050705:distribution/EKBEILLIVPB4U` | `Name=proto2-cdn-poc`, `Project=proto2`, `Owner=Gabriel` |

**Modificado:**

| Recurso | Mudança | Tags |
|---|---|---|
| Parâmetro `/proto1/prod/CSRF_TRUSTED_ORIGINS` (`SecureString`) | `https://dtc04jzwbvzxu.cloudfront.net` acrescentado ao valor (versão 3) | `Project=proto2`, `PreviousProject=proto1`, `Owner=Gabriel`, `PreviousOwner=Pedro` |
| Containers da `proto1-app` | Recriados com o `.env` novo, sem rebuild (mesmas imagens, commit `33a8a81`) | — (a instância não foi alterada) |

*(etapa 2: distribuição `proto2-cdn`, `/proto2/prod/CSRF_TRUSTED_ORIGINS` e CORS do bucket.)*

## 7. Verificação

### 7.1 PoC (2026-12-08)

**Fluxo completo no navegador**, numa janela anônima, pelo endereço
`https://dtc04jzwbvzxu.cloudfront.net`: cadastro do usuário `teste_cdn`, login, edição do nome
no perfil e logout, todos sem erro.

Depois do login, os cookies `__Host-access_token` e `__Host-csrf_token` estão no domínio
`dtc04jzwbvzxu.cloudfront.net`, com `Path=/`, **HttpOnly**, **Secure** e **SameSite=Lax**:

![Logado pela CloudFront, com os cookies __Host- no DevTools](img/report_15_cloudfront_06_poc_login_cookies.png)

Na aba de rede, todas as requisições vão para o domínio da CloudFront: `GET me`
**401** antes do login (esperado), `GET csrf` 200, **`POST login` 200**, `GET me` 200 e, na
edição do perfil, `GET csrf` 200 e **`PATCH me` 200**. Em produção, o `PATCH` só passa com o
`Origin` em `CSRF_TRUSTED_ORIGINS` e um `X-CSRF-Token` válido: o 200 prova que o CSRF
funciona pela CloudFront.

![Requisições pela CloudFront: login 200 e PATCH do perfil 200](img/report_15_cloudfront_07_poc_rede.png)

**No CloudShell:**

```bash
CDN=dtc04jzwbvzxu.cloudfront.net
curl -s -o /dev/null -D - "https://$CDN/api/health" | grep -i -E "^HTTP|x-cache|strict-transport"
curl -s "https://$CDN/api/health"; echo
curl -sI "http://$CDN/" | grep -i -E "^HTTP|^location"
```

```text
HTTP/2 200
strict-transport-security: max-age=86400
x-cache: Miss from cloudfront
{"status":"ok","db":"ok"}
HTTP/1.1 301 Moved Permanently
Location: https://dtc04jzwbvzxu.cloudfront.net/
```

- `Miss from cloudfront` em `/api/*`: a API não vai para o cache (`CachingDisabled`).
- O HSTS vem do Nginx da proto1, repassado pela CloudFront.
- HTTP redireciona para HTTPS na própria CloudFront.

![Verificação no CloudShell](img/report_15_cloudfront_08_poc_cloudshell.png)

O acesso direto `https://52-15-241-143.sslip.io` continua funcionando.

| Critério da PoC (issue) | Resultado |
|---|---|
| Distribuição com origem `52-15-241-143.sslip.io` (HTTPS) | ✅ |
| `/api/*` sem cache, encaminhando cookies, `Origin` e `X-CSRF-Token` (AllViewerExceptHostHeader) | ✅ |
| Endereço da CloudFront em `/proto1/prod/CSRF_TRUSTED_ORIGINS`, com retag | ✅ |
| Redeploy da proto1 | ✅ sem rebuild, como pede o aviso da #105 |
| Cadastro, login, escrita com CSRF e logout pela CloudFront | ✅ |

### 7.2 Versão final *(etapa 2)*

Pendente: `curl -I https://<dist>.cloudfront.net/api/health/live` com HSTS, login completo no
navegador e o DNS do ALB direto respondendo 403.

## 8. Como conectar / integrar

- **PoC:** `https://dtc04jzwbvzxu.cloudfront.net` serve a proto1 com o mesmo banco e os mesmos
  usuários do acesso direto pelo sslip. Cada endereço tem a própria sessão (cookies `__Host-`
  sem `Domain`).
- **Troca da proto1 pela proto2 (#87):** quando a `proto1-app` for parada, a PoC fica sem
  origem e deixa de responder; ela é apagada no teardown (#26).
- *(etapa 2: o endereço da versão final vai para `/proto2/prod/CSRF_TRUSTED_ORIGINS` (#81) e
  para o CORS do bucket de mídia (#79); o ALB aceita só a CloudFront com o header secreto
  (#83).)*

## 9. Custos

| Item | Preço | Uso | Custo |
|---|---|---|---|
| Transferência para a internet | 1 TB por mês grátis | Testes da equipe (alguns MB) | US$ 0 |
| Requisições HTTPS | 10 milhões por mês grátis | Poucas centenas | US$ 0 |
| Distribuição parada | sem custo fixo no pay-as-you-go | — | US$ 0 |
| WAF, Origin Shield, logs | não habilitados | — | US$ 0 |

Estimativa geral da sprint no report 09 (CloudFront: US$ 0).

## 10. Problemas encontrados e soluções

| Problema | Solução |
|---|---|
| A tela de criação da CloudFront mudou (assistente em 5 passos: *Get started*, *Specify origin*, *Enable security*, *Get TLS certificate*, *Review and create*), e as opções da origem e do cache aparecem só em *Customize*. A *price class* não é perguntada na criação | Configuração feita pelos passos do assistente, com *Customize origin settings* e *Customize cache settings*; a *price class* foi ajustada depois, em **General → Settings → Edit** (seção 4.1) |
| Na primeira edição do parâmetro (versão 2), o endereço da CloudFront foi salvo **sem `https://`** (`https://52-15-241-143.sslip.io,dtc04jzwbvzxu.cloudfront.net`) | Detectado antes de aplicar na EC2. A API valida cada origem na inicialização e recusaria subir com um endereço sem esquema, derrubando a proto1. Corrigido na versão 3, antes do `load-env.sh` |
| `curl -sI https://<dist>/api/health` respondeu **405** (`x-cache: Error from cloudfront`) | Não é erro da CloudFront: `-I` faz `HEAD`, e o `/api/health` só aceita `GET`. A verificação usa `curl -s -o /dev/null -D -` (GET, mostrando os cabeçalhos) |
| O painel *Billing* da distribuição mostra "Missing permissions" | É só o console sem permissão para exibir dados de cobrança com o login do membro; a distribuição é *pay-as-you-go* (revisão da criação) e funciona normalmente |

## 11. Como desfazer

**PoC:**

1. Voltar o parâmetro para só o sslip, se a proto1 ainda estiver no ar:
   Parameter Store → `/proto1/prod/CSRF_TRUSTED_ORIGINS` → **Edit** →
   `https://52-15-241-143.sslip.io`. Na `proto1-app`, pelo Session Manager, como root:
   `cd /opt/proto1 && bash ./infra/ec2/load-env.sh && docker compose -f docker-compose.prod.yml up -d --no-build --wait`.
2. CloudFront → `proto2-cdn-poc` → **Disable**; espere o *Last modified* sair de
   *Deploying* (alguns minutos) e então **Delete**. Uma distribuição habilitada não pode ser
   apagada. Pelo CLI, o mesmo exige o `ETag` da configuração:

   ```bash
   ID=EKBEILLIVPB4U
   aws cloudfront get-distribution-config --id "$ID" > poc.json
   aws cloudfront update-distribution --id "$ID" --if-match "$(jq -r .ETag poc.json)" \
     --distribution-config "$(jq '.DistributionConfig | .Enabled = false' poc.json)" >/dev/null
   aws cloudfront wait distribution-deployed --id "$ID"
   aws cloudfront delete-distribution --id "$ID" \
     --if-match "$(aws cloudfront get-distribution --id "$ID" --query ETag --output text)"
   ```

O report 08 (teardown, #26) consolida a ordem de exclusão dos dois protótipos.

## 12. Referências

- [Criar uma distribuição CloudFront](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/distribution-web-creating-console.html)
- [Origens customizadas e configurações de origem](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/DownloadDistValuesOrigin.html)
- [Cache policies gerenciadas](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/using-managed-cache-policies.html)
- [Origin request policies gerenciadas](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/using-managed-origin-request-policies.html)
- [Price classes](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/PriceClass.html)
- [Preços da CloudFront](https://aws.amazon.com/cloudfront/pricing/)
- [Cookies com prefixo `__Host-` (MDN)](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Set-Cookie#cookie_prefixes)
- ARQUITETURA.md: §8.16 (CloudFront), §9.2 (aviso da #105) e ADR-020; `docs/DECISAO_AUTENTICACAO.md`
