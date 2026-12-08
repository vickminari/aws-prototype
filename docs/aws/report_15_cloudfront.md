# Report 15 — CloudFront com HTTPS

| Campo | Valor |
|---|---|
| Responsável | Gabriel Lopes |
| Issue | #84 |
| Data | 2026-12-08 (PoC e versão final) |
| Projeto (AWS Settings) | `proto-tes` |
| Região | Global (CloudFront); Parameter Store e EC2 em `us-east-2` (Ohio) |
| Como foi criado | PoC pelo console (seção 4.1); versão final pelo script no CloudShell (seção 4.2) |
| Script relacionado | `infra/scripts/15_cloudfront.sh` + `infra/cloudfront/proto2-cdn.json` (versão final) |

A issue é entregue em duas etapas, cada uma com um PR (como a #23 da sprint 1):

1. **PoC na frente da `proto1-app`** (PR #119, `Refs #84`): valida cookies `__Host-` e CSRF pelo
   domínio da CloudFront antes de existir ALB com instâncias. Criada pelo console.
2. **Versão final na frente do `proto2-alb`** (`Closes #84`): a distribuição `proto2-cdn`, criada
   pelo `15_cloudfront.sh`, mais o endereço novo no CSRF da proto2 e no CORS do bucket.

As duas foram concluídas em 2026-12-08. O login pelo navegador na versão final depende das
instâncias do app atrás do ALB (#85) e é verificado no deploy (#87); até lá, a verificação vai
até o ALB (seção 7.2).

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
- Versão final: `proto2-alb` e `proto2-tg-app` (report 14, #83), segredo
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
  final, o HSTS passa para a CloudFront (seção 3.4).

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

### 3.4 Versão final — `proto2-cdn`

A configuração está versionada em `infra/cloudfront/proto2-cdn.json`. Só o que muda em relação
à PoC:

| Configuração | Valor | Por quê |
|---|---|---|
| Nome (*Comment*) / tags | `proto2-cdn`; `Name=proto2-cdn`, `Project=proto2`, `Owner=Gabriel` | O "Distribution name" do console novo é o antigo campo *Comment* |
| Origem | `proto2-alb-516917016.us-east-2.elb.amazonaws.com`, **HTTP only**, porta 80 | O ALB só tem listener HTTP: o HTTPS termina na CloudFront, com o certificado `*.cloudfront.net` (ADR-020). O trecho CloudFront → ALB fica dentro da rede da AWS |
| Custom header | **`X-Origin-Verify: <segredo>`**, valor de `/proto2/infra/ORIGIN_VERIFY_SECRET` | O listener do ALB só encaminha quem traz o header certo; o resto recebe 403 (report 14) |
| Response headers policy | **`Managed-SecurityHeadersPolicy`** nos três comportamentos | Atrás do ALB, o Nginx roda sem certificado e não manda HSTS. A policy acrescenta `Strict-Transport-Security: max-age=31536000` (1 ano), `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy` e `X-XSS-Protection` |
| Comportamentos, *price class*, WAF, *pay-as-you-go* | iguais aos da PoC | A PoC testou exatamente essa combinação |

Com a origem em HTTP, o problema do certificado (seção 3.2) não existe, mas a
`AllViewerExceptHostHeader` continua certa: o ALB decide pelo header secreto, não pelo `Host`,
e a API não usa o `Host`.

**Header secreto + prefix list (duas barreiras).** O `proto2-sg-alb` só aceita a porta 80 vinda
da prefix list `com.amazonaws.global.cloudfront.origin-facing` (report 13). Essa lista contém os
IPs de **todas** as distribuições CloudFront, inclusive as de outras contas: sozinha, ela
deixaria qualquer pessoa criar uma distribuição apontando para o nosso ALB e contornar a nossa
(e as políticas dela). O header resolve isso: só a `proto2-cdn` conhece o segredo, e o ALB
responde 403 a quem não o envia. É o mecanismo recomendado pela AWS para restringir um ALB à
CloudFront (seção 12).

**O segredo nunca aparece.** O script lê o parâmetro, confere o formato (hexadecimal, até 128
caracteres, limite da condição de header do ALB), monta a configuração em memória e a grava num
arquivo temporário com permissão 600, apagado logo depois da criação. As consultas de
conferência mostram só o **nome** do header. No console, a tela *Edit origin* mostra o valor:
por isso os prints são só da lista de origens e dos comportamentos.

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

### 4.2 Versão final (2026-12-08)

Pelo CloudShell, com o repositório clonado na branch da issue. O CloudShell de cada membro é
separado (a pasta pessoal não é compartilhada), então o clone foi feito no ambiente do
responsável:

```bash
git clone https://github.com/vickminari/aws-prototype.git ~/aws-prototype
cd ~/aws-prototype
git switch infra/84-cloudfront-final      # commit 9b7283b
export OWNER=Gabriel
bash infra/scripts/15_cloudfront.sh
```

Saída (blocos 0/4 a 2/4; os blocos 3/4 e 4/4 estão na seção 7.2):

```text
==> 0/4 Localizando o proto2-alb, o segredo de origem e as políticas gerenciadas
    ALB: proto2-alb-516917016.us-east-2.elb.amazonaws.com
    Segredo de origem: /proto2/infra/ORIGIN_VERIFY_SECRET (valor não exibido)
    Políticas gerenciadas encontradas.
Owner: Gabriel

==> 1/4 Criando a distribuição proto2-cdn
    CDN_DISTRIBUTION_ID=E1E4PFN2G17WF5
    CDN_DISTRIBUTION_ARN=arn:aws:cloudfront::490711050705:distribution/E1E4PFN2G17WF5
    CDN_DOMAIN=d650hdzjflpz8.cloudfront.net
    CDN_ORIGIN=https://d650hdzjflpz8.cloudfront.net

==> 2/4 Esperando a proto2-cdn ser publicada (de 5 a 15 minutos)
    Publicada.
```

![Execução do 15_cloudfront.sh: distribuição criada, configuração e teste do caminho até o ALB](img/report_15_cloudfront_09_final_script.png)

**Endereço no CSRF da proto2**, com o script do Pedro (report 12, §4.2). Ele só cria o
parâmetro que falta e preserva os outros:

```bash
SUFIXO=grupob31641132 CSRF_TRUSTED_ORIGINS=https://d650hdzjflpz8.cloudfront.net \
  bash infra/scripts/12_iam_ssm.sh
```

O `/proto2/prod/CSRF_TRUSTED_ORIGINS` (`SecureString`, versão 1, valor
`https://d650hdzjflpz8.cloudfront.net`) aparece na tabela final; os demais parâmetros saíram
como "já existe e será preservado".

![Parâmetros /proto2/prod/ com o CSRF_TRUSTED_ORIGINS novo](img/report_15_cloudfront_10_final_csrf.png)

**Endereço no CORS do bucket de mídia**, com o script do Pedro (report 10). Ele reaplica a
configuração do bucket com os mesmos valores e grava o CORS com as duas origens:

```bash
SUFIXO=grupob31641132 CLOUDFRONT_ORIGIN=https://d650hdzjflpz8.cloudfront.net \
  bash infra/scripts/10_s3_media.sh
```

```json
"AllowedOrigins": [
    "http://localhost:5173",
    "https://d650hdzjflpz8.cloudfront.net"
]
```

![CORS do proto2-media-grupob31641132 com a origem da CloudFront](img/report_15_cloudfront_11_final_cors.png)

Os dois scripts regravam a tag `Owner` com o `OWNER` de quem roda; ela foi devolvida para
`Pedro` no bucket e nas roles (seção 10).

No console, a distribuição criada pelo script:

![proto2-cdn: domínio d650hdzjflpz8.cloudfront.net, price class North America and Europe](img/report_15_cloudfront_12_final_geral.png)

![Comportamentos da proto2-cdn: origem proto2-alb e SecurityHeadersPolicy nos três](img/report_15_cloudfront_13_final_behaviors.png)

## 5. Equivalente via AWS CLI

A PoC é temporária (sai na troca da proto1 pela proto2, #87, e no teardown, #26) e foi feita só
pelo console. A **versão final** foi criada pelo script, que a recria numa conta limpa:

```bash
export OWNER=<SeuNome>
bash infra/scripts/15_cloudfront.sh
```

| Bloco | O que faz |
|---|---|
| `00_env.sh` / `lib.sh` | Prefixo `proto2`, `require_env` (CLI, sessão e `OWNER`), `log`, `fail`, `save_output` |
| 0/4 | DNS do `proto2-alb` (`describe-load-balancers`); **para** se alguma distribuição já usar o ALB como origem (`list-distributions`), para não criar um segundo endereço público; lê o segredo e confere o formato; busca pelo nome os IDs das quatro políticas gerenciadas (`list-cache-policies`, `list-origin-request-policies`, `list-response-headers-policies`) |
| 1/4 | Preenche `infra/cloudfront/proto2-cdn.json` em memória (DNS, segredo, IDs das políticas, `Owner`, `CallerReference` com data e hora), grava num arquivo temporário com permissão 600 e faz `create-distribution-with-tags`; o arquivo é apagado em seguida. Salva `CDN_DISTRIBUTION_ID`, `CDN_DISTRIBUTION_ARN`, `CDN_DOMAIN` e `CDN_ORIGIN` |
| 2/4 | `wait distribution-deployed` |
| 3/4 | `get-distribution` (resumo, origens só com o nome do header, comportamentos) e `list-tags-for-resource` |
| 4/4 | `curl` em `https://<dist>/api/health/live`, no `http://` (redirect) e no ALB direto, com a interpretação do resultado (503 = header aceito e target group vazio; 403 = header recusado) |

O script tem teste automatizado (`backend/tests/integration/test_cloudfront_script.py`, no CI):
roda o script com `aws` e `curl` falsos e confere a configuração enviada (origem, header,
comportamentos e políticas), que o segredo não aparece nas saídas nem no `outputs.env`, as
saídas gravadas, a parada quando o ALB já é origem de outra distribuição e a recusa de
segredos inválidos.

## 6. Recursos criados

| Recurso | Nome | ID / domínio | Tags |
|---|---|---|---|
| Distribuição CloudFront (PoC) | `proto2-cdn-poc` | `EKBEILLIVPB4U` · `dtc04jzwbvzxu.cloudfront.net`<br>`arn:aws:cloudfront::490711050705:distribution/EKBEILLIVPB4U` | `Name=proto2-cdn-poc`, `Project=proto2`, `Owner=Gabriel` |

**Modificado:**

| Recurso | Mudança | Tags |
|---|---|---|
| Parâmetro `/proto1/prod/CSRF_TRUSTED_ORIGINS` (`SecureString`) | `https://dtc04jzwbvzxu.cloudfront.net` acrescentado ao valor (versão 3) | `Project=proto2`, `PreviousProject=proto1`, `Owner=Gabriel`, `PreviousOwner=Pedro` |
| Containers da `proto1-app` | Recriados com o `.env` novo, sem rebuild (mesmas imagens, commit `33a8a81`) | — (a instância não foi alterada) |

**Versão final:**

| Recurso | Nome | ID / domínio | Tags |
|---|---|---|---|
| Distribuição CloudFront | `proto2-cdn` | `E1E4PFN2G17WF5` · **`d650hdzjflpz8.cloudfront.net`**<br>`arn:aws:cloudfront::490711050705:distribution/E1E4PFN2G17WF5` | `Name=proto2-cdn`, `Project=proto2`, `Owner=Gabriel` |
| Parâmetro SSM | `/proto2/prod/CSRF_TRUSTED_ORIGINS` (`SecureString`) | valor `https://d650hdzjflpz8.cloudfront.net`, versão 1 | `Project=proto2`, `Owner=Gabriel` |

| Recurso modificado | Mudança | Tags |
|---|---|---|
| Bucket `proto2-media-grupob31641132` (#79) | `https://d650hdzjflpz8.cloudfront.net` acrescentado ao `AllowedOrigins` do CORS | inalteradas: `Project=proto2`, `Owner=Pedro` (seção 10) |

Usados sem alteração: `proto2-alb`, `proto2-sg-alb` e `/proto2/infra/ORIGIN_VERIFY_SECRET`. As
roles `proto2-app-role` e `proto2-worker-role` foram reaplicadas pelo `12_iam_ssm.sh` com o
mesmo conteúdo.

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

### 7.2 Versão final (2026-12-08)

**Configuração** (bloco 3/4 do script):

```text
| Comentario |            Dominio             |       Id        |   PriceClass    |  Status    |
|  proto2-cdn|  d650hdzjflpz8.cloudfront.net  |  E1E4PFN2G17WF5 |  PriceClass_100 |  Deployed  |

|     Headers     |                      Origem                        | Porta  |  Protocolo  |
|  X-Origin-Verify|  proto2-alb-516917016.us-east-2.elb.amazonaws.com  |  80    |  http-only  |

|                 Cache                |   Caminho    |                Headers                |                 Metodos                 |               OrigemReq                |       Viewer        |
|  4135ea2d-6df8-44a3-9df3-4b5a84be39ad|  Default (*) |  67f7725c-6f97-4210-82d7-5512b31e9d03 |  HEAD,GET                               |  b689b0a8-53d0-40ab-baf2-68738e2966ac  |  redirect-to-https  |
|  4135ea2d-6df8-44a3-9df3-4b5a84be39ad|  /api/*      |  67f7725c-6f97-4210-82d7-5512b31e9d03 |  HEAD,DELETE,POST,GET,OPTIONS,PUT,PATCH |  b689b0a8-53d0-40ab-baf2-68738e2966ac  |  redirect-to-https  |
|  658327ea-f89d-4fab-a63d-7e88639e58f6|  /assets/*   |  67f7725c-6f97-4210-82d7-5512b31e9d03 |  HEAD,GET                               |  None                                  |  redirect-to-https  |

Tags: Name=proto2-cdn, Owner=Gabriel, Project=proto2
```

Os IDs são das políticas gerenciadas: `4135ea2d…` = `CachingDisabled`, `658327ea…` =
`CachingOptimized`, `b689b0a8…` = `AllViewerExceptHostHeader`, `67f7725c…` =
`SecurityHeadersPolicy`.

**Caminho até o ALB** (bloco 4/4):

```text
==> 4/4 Testando https://d650hdzjflpz8.cloudfront.net/api/health/live
x-cache: Error from cloudfront
x-frame-options: SAMEORIGIN
x-content-type-options: nosniff
strict-transport-security: max-age=31536000
    HTTP 503: o ALB aceitou o header e não há instâncias no target group ainda (#85). Esperado.
    http:// → 301 https://d650hdzjflpz8.cloudfront.net/
    ALB direto, sem a CloudFront: HTTP 000 (000 = timeout do SG, esperado)
```

O 503 vem do próprio ALB, e não da CloudFront:

```bash
curl -s -D - https://d650hdzjflpz8.cloudfront.net/api/health/live | grep -i -E "^HTTP|^server|<title>"
```

```text
HTTP/2 503
server: awselb/2.0
<head><title>503 Service Temporarily Unavailable</title></head>
```

Ou seja: a CloudFront chegou ao ALB; o ALB **aceitou o header** (com o header errado, a
resposta seria o 403 fixo do listener) e tentou encaminhar ao `proto2-tg-app`, que está vazio
até a #85. Os headers de segurança e o HSTS de 1 ano vêm da `SecurityHeadersPolicy`.

| Critério da versão final (issue) | Resultado |
|---|---|
| `15_cloudfront.sh` com a configuração em JSON versionada | ✅ `infra/cloudfront/proto2-cdn.json`; script executado na conta |
| Origem ALB HTTP-only com `X-Origin-Verify` | ✅ |
| `/api/*` CachingDisabled + AllViewerExceptHostHeader, todos os métodos; `/assets/*` CachingOptimized; padrão sem cache | ✅ |
| Response headers policy com HSTS; redirect para HTTPS; `PriceClass_100`; tags | ✅ |
| `/proto2/prod/CSRF_TRUSTED_ORIGINS` e CORS do bucket | ✅ |
| `curl` em `/api/health/live` com HSTS | ✅ HSTS presente; **503** até existirem instâncias (#85) |
| DNS do ALB direto barrado | ✅ timeout pelo SG. O 403 de quem passa pelo SG sem o header foi verificado no report 14 (regra temporária para o IP do CloudShell) |
| Login completo no navegador | ⏳ depende das instâncias do app (#85); verificado no deploy (#87, "fluxo completo pelo domínio da CloudFront"). A PoC já provou cookies e CSRF com a mesma configuração de comportamentos |

## 8. Como conectar / integrar

- **PoC:** `https://dtc04jzwbvzxu.cloudfront.net` serve a proto1 com o mesmo banco e os mesmos
  usuários do acesso direto pelo sslip. Cada endereço tem a própria sessão (cookies `__Host-`
  sem `Domain`).
- **Troca da proto1 pela proto2 (#87):** quando a `proto1-app` for parada, a PoC fica sem
  origem e deixa de responder; ela é apagada no teardown (#26).
- **Versão final:** **`https://d650hdzjflpz8.cloudfront.net`** é o endereço público da proto2.
  - API e worker: o `load-env.sh` das instâncias lê `/proto2/prod/CSRF_TRUSTED_ORIGINS` (#85,
    #86, #87).
  - Upload direto ao S3: o navegador envia a partir desse endereço, liberado no CORS do bucket.
  - ALB (#83): aceita só a CloudFront (prefix list no SG) e só com o header secreto (listener).
  - Se o segredo for trocado, os dois lados mudam juntos: a regra do listener (report 14) e o
    custom header da origem da `proto2-cdn`.
  - O endereço vai para o README e para a apresentação no deploy (#87).

## 9. Custos

| Item | Preço | Uso | Custo |
|---|---|---|---|
| Transferência para a internet | 1 TB por mês grátis | Testes da equipe (alguns MB) | US$ 0 |
| Requisições HTTPS | 10 milhões por mês grátis | Poucas centenas | US$ 0 |
| Distribuições paradas (PoC e final) | sem custo fixo no pay-as-you-go | — | US$ 0 |
| WAF, Origin Shield, logs | não habilitados | — | US$ 0 |
| Trecho CloudFront → ALB | transferência da AWS para a CloudFront não é cobrada | — | US$ 0 (o ALB é cobrado no report 14) |

Estimativa geral da sprint no report 09 (CloudFront: US$ 0).

## 10. Problemas encontrados e soluções

| Problema | Solução |
|---|---|
| A tela de criação da CloudFront mudou (assistente em 5 passos: *Get started*, *Specify origin*, *Enable security*, *Get TLS certificate*, *Review and create*), e as opções da origem e do cache aparecem só em *Customize*. A *price class* não é perguntada na criação | Configuração feita pelos passos do assistente, com *Customize origin settings* e *Customize cache settings*; a *price class* foi ajustada depois, em **General → Settings → Edit** (seção 4.1) |
| Na primeira edição do parâmetro (versão 2), o endereço da CloudFront foi salvo **sem `https://`** (`https://52-15-241-143.sslip.io,dtc04jzwbvzxu.cloudfront.net`) | Detectado antes de aplicar na EC2. A API valida cada origem na inicialização e recusaria subir com um endereço sem esquema, derrubando a proto1. Corrigido na versão 3, antes do `load-env.sh` |
| `curl -sI https://<dist>/api/health` respondeu **405** (`x-cache: Error from cloudfront`) | Não é erro da CloudFront: `-I` faz `HEAD`, e o `/api/health` só aceita `GET`. A verificação usa `curl -s -o /dev/null -D -` (GET, mostrando os cabeçalhos) |
| O painel *Billing* da distribuição mostra "Missing permissions" | É só o console sem permissão para exibir dados de cobrança com o login do membro; a distribuição é *pay-as-you-go* (revisão da criação) e funciona normalmente |
| O repositório não estava no CloudShell, embora outros membros já tivessem rodado scripts | O CloudShell de cada membro é separado: a pasta pessoal não é compartilhada. Clone feito no ambiente do responsável (seção 4.2) |
| Ao rodar o `12_iam_ssm.sh` e o `10_s3_media.sh` (do Pedro) para o CSRF e o CORS, a tag **`Owner` mudou de `Pedro` para `Gabriel`** no bucket `proto2-media-grupob31641132`, nas roles `proto2-app-role` e `proto2-worker-role` e nos instance profiles: os dois scripts regravam as tags com o `OWNER` de quem roda, mesmo em recursos que já existem | Nenhuma permissão nem configuração mudou, só a tag. Devolvida no mesmo dia: `aws s3api put-bucket-tagging ... TagSet=[{Key=Project,Value=proto2},{Key=Owner,Value=Pedro}]` no bucket e `aws iam tag-role` / `tag-instance-profile --tags Key=Owner,Value=Pedro` nas roles; conferido com `get-bucket-tagging`, `list-role-tags` e `list-instance-profile-tags`. Quem rodar esses scripts de novo para acrescentar uma origem deve usar `OWNER=Pedro` (o dono dos recursos) |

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

**Versão final:**

1. Tirar o endereço do CORS do bucket e apagar o parâmetro do CSRF (com `OWNER=Pedro` no
   `10_s3_media.sh`, ou pelo console em S3 → bucket → Permissions → CORS):

   ```bash
   aws ssm delete-parameter --name /proto2/prod/CSRF_TRUSTED_ORIGINS
   SUFIXO=grupob31641132 OWNER=Pedro bash infra/scripts/10_s3_media.sh   # sem CLOUDFRONT_ORIGIN
   ```

2. Desabilitar e apagar a `proto2-cdn` (`E1E4PFN2G17WF5`), com os mesmos comandos da PoC acima
   trocando o `ID`. O `15_cloudfront.sh` só pode ser rodado de novo depois disso, porque para se
   o ALB já for origem de alguma distribuição.

O report 08 (teardown, #26) consolida a ordem de exclusão dos dois protótipos.

## 12. Referências

- [Criar uma distribuição CloudFront](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/distribution-web-creating-console.html)
- [Origens customizadas e configurações de origem](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/DownloadDistValuesOrigin.html)
- [Cache policies gerenciadas](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/using-managed-cache-policies.html)
- [Origin request policies gerenciadas](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/using-managed-origin-request-policies.html)
- [Price classes](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/PriceClass.html)
- [Response headers policies gerenciadas](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/using-managed-response-headers-policies.html)
- [Restringir o acesso a um ALB pela CloudFront (custom header)](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/restrict-access-to-load-balancer.html)
- [AWS CLI — `create-distribution-with-tags`](https://docs.aws.amazon.com/cli/latest/reference/cloudfront/create-distribution-with-tags.html)
- [Preços da CloudFront](https://aws.amazon.com/cloudfront/pricing/)
- [Cookies com prefixo `__Host-` (MDN)](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Set-Cookie#cookie_prefixes)
- ARQUITETURA.md: §8.15 (ALB), §8.16 (CloudFront), §9.2 (aviso da #105) e ADR-020; reports 10, 12, 13 e 14; `docs/DECISAO_AUTENTICACAO.md`
