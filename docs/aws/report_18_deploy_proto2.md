# Report 18 — Deploy por instance refresh e cutover da proto1

| Campo | Valor |
|---|---|
| Responsável | Jailson Zarur |
| Issue | #87 |
| Data | 2026-12-08 (22:50–23:10 de Brasília; 01:50–02:10 UTC de 09/12) |
| Projeto (AWS Settings) | `proto-tes` |
| Região | `us-east-2` (Ohio) |
| Como foi feito | Script `infra/scripts/18_deploy.sh` e comandos do cutover no CloudShell (seção 4) |
| Script relacionado | `infra/scripts/18_deploy.sh` (usa `00_env.sh` e `lib.sh`, com `PROJECT=proto2`) |

> **Resultado:** em 2026-12-08 a versão da `main` (`832e7eaa`, merge do PR #127 `dev → main`) foi implantada pelo `18_deploy.sh`, com **380 de 380** respostas HTTP 200 no `/api/health` durante o instance refresh. A `proto1-app` foi aposentada: o `proto1-eip` foi liberado e o `proto1-sg-db` só aceita o app e os workers da sprint 2.

## 1. Objetivo

Definir como uma versão nova chega à AWS e aposentar o que sobrou da sprint 1.

- **Deploy contínuo:** um comando no CloudShell grava o SHA da versão em `/proto2/prod/IMAGE_TAG` e faz o Auto Scaling trocar as instâncias do app e dos workers (*instance refresh*), sem tirar o site do ar. Rollback é o mesmo comando com o SHA anterior.
- **Nginx só HTTP:** o HTTPS termina na CloudFront (ADR-020); saem o certificado do Let's Encrypt, o `certbot` e o modo HTTPS da imagem `web`.
- **Cutover da proto1:** a `proto1-app` já foi parada na #85 (report 16, seção 2); aqui saem o Elastic IP e a regra do banco que a aceitava.

O deploy **não é automático**. Um merge na `dev` ou na `main` só publica as imagens no GHCR (`images.yml`); o que roda na AWS muda apenas quando alguém roda o script (ADR-031). Nenhuma credencial da AWS fica no GitHub.

## 2. Pré-requisitos

| Item | Report / issue | Como o script confere |
|---|---|---|
| `proto2-asg-app` e o `proto2-tg-app` | 16 (#85), 14 (#83) | `describe-auto-scaling-groups`; para se o grupo não existir |
| `proto2-asg-worker` | 17 (#86) | Opcional: sem o grupo, só o app é trocado |
| `proto2-cdn` | 15 (#84) | Comentário da distribuição; o curl de disponibilidade usa o domínio dela |
| Imagens `api`, `web` e `worker` com a tag = SHA | #65 (`images.yml`) | Consulta ao GHCR, sem login |
| `docker-compose.app.yml` e `docker-compose.worker.yml` no commit | #85, #86 | Consulta ao GitHub (`raw.githubusercontent.com`) |
| O repositório atualizado no CloudShell | — | `git pull` antes de rodar (seção 4) |

**Qual SHA implantar (ADR-031, ARQ §9.4).** Depois do freeze (05/12), a versão da apresentação deve ser da `main`. A `main` só tem imagens depois do primeiro PR `dev → main` (é ele que leva o `images.yml` para lá): o SHA a usar é o do merge commit, depois que o workflow *Images* dele terminar (GitHub → Actions → Images → branch `main`). Um SHA da `dev` também funciona tecnicamente; a escolha é da equipe.

**Regra de migração.** O RDS é compartilhado: um SHA que não conhece uma migração já aplicada não sobe (o Alembic falha e a instância nunca fica saudável). O script compara o SHA novo com o que está em produção pela API do GitHub e para se o atual tiver migrações que o novo não tem (seção 3).

## 3. Decisões e configurações

### Instance refresh

| Configuração | Valor | Por quê |
|---|---|---|
| Estratégia | `Rolling` | A única do instance refresh: troca as instâncias por lotes, respeitando as porcentagens abaixo |
| `MinHealthyPercentage` | **100** | Nenhuma instância saudável sai antes de a substituta estar saudável: o site não perde capacidade |
| `MaxHealthyPercentage` | **200** | O grupo pode dobrar durante o refresh: lança a nova primeiro e só depois encerra a antiga. Com 1 instância, fica com 2 por alguns minutos |
| `SkipMatching` | `false` | O launch template não muda num deploy (o que muda é o `IMAGE_TAG`); com `true` o refresh acharia todas as instâncias iguais ao template e não trocaria nenhuma |
| Warm-up | o do grupo (300 s no app) | A instância nova só conta como pronta depois do boot, do pull das imagens e das migrações |
| Health check | o do grupo | No app, o do ALB (`/api/health/live`); no worker, o do EC2 |
| Grupo em 0 instâncias | não é trocado | Não há o que trocar: a próxima instância (manhã, scale-out ou fila) já lê o SHA novo |

Como a instância lê o `IMAGE_TAG` no boot (user data, report 16), o refresh não precisa de launch template novo: basta gravar o parâmetro e criar instâncias novas. Instâncias criadas por scale-out depois do deploy também nascem na versão nova, então o grupo roda sempre o mesmo SHA.

**Workers.** No refresh do `proto2-asg-worker`, o encerramento da instância antiga manda `SIGTERM` ao worker, que devolve o job em andamento à fila na hora (#72, report 17); o worker novo o refaz do início.

### O que o script confere antes de mudar qualquer coisa

| Checagem | Se falhar |
|---|---|
| `IMAGE_TAG` com 40 caracteres hexadecimais minúsculos | Para; um SHA curto ou nome de branch não é tag de imagem |
| Imagens `api`, `web` e `worker` com essa tag no GHCR | Para; o workflow *Images* do commit ainda não terminou ou falhou no smoke test |
| Os dois arquivos compose no commit | Para; o user data não teria o que subir |
| Migrações (comparação `novo...atual` na API do GitHub): os commits do SHA atual que o novo não tem trazem arquivo em `backend/alembic/versions/`? | Para, com o nome da migração. Sem migração no meio, segue e avisa que é um rollback seguro. `SKIP_MIGRATION_CHECK=1` pula a comparação quando a API do GitHub não responde |
| Refresh já em andamento em algum grupo | Para; dois refreshes não podem rodar juntos no mesmo grupo |

Só depois disso o script grava o parâmetro e dispara os refreshes.

### Disponibilidade medida durante o refresh

Enquanto acompanha o refresh, o script faz um `curl` por segundo em `https://<dist>.cloudfront.net/api/health` e grava horário e código HTTP em `infra/.state/deploy-<sha7>-disponibilidade.log`. No fim, mostra quantas respostas foram 200 e lista as outras. É a evidência pedida na issue ("refresh concluído sem indisponibilidade").

### Nginx só HTTP

| Antes (sprint 1) | Agora |
|---|---|
| `app.conf`, `http.conf`, `https.conf`, `http-redirect.conf` e o `40-https.sh`, que escolhia o modo ao iniciar conforme existisse o certificado | Um arquivo, `frontend/nginx/default.conf`: `listen 80` e nada mais |
| HSTS no `https.conf` | HSTS da CloudFront (`SecurityHeadersPolicy`, report 15) |
| `X-Forwarded-Proto $scheme` (`https` com o certificado) | `X-Forwarded-Proto https` fixo: o usuário sempre chega por HTTPS (a CloudFront redireciona), mas o trecho ALB → instância é HTTP |
| Mantidos | SPA (`try_files $uri /index.html`), proxy de `/api/` para `http://api:8000`, gzip, `client_max_body_size 3m` (só o avatar passa pela API) e os headers `X-Content-Type-Options`, `X-Frame-Options` e `Referrer-Policy` |

Também saíram do repositório o `docker-compose.prod.yml` (com o serviço `certbot`) e o `infra/ec2/deploy.sh`, o deploy da sprint 1 por build na própria EC2 (report 07). Eles continuam no histórico do git.

## 4. Passo a passo

### 4.1 Deploy

Executado em 2026-12-08, no CloudShell, com o SHA do merge commit do PR #127 (`dev → main`), depois que o workflow *Images* da `main` publicou as três imagens. O repositório do CloudShell foi atualizado antes (o `18_deploy.sh` nasce nesta issue):

```bash
cd ~/aws-prototype && git fetch origin && git switch dev && git pull --ff-only
export OWNER=Jailson AWS_PAGER=""
aws ssm get-parameter --name /proto2/prod/IMAGE_TAG --with-decryption --query Parameter.Value --output text
IMAGE_TAG=832e7eaa6d13d38a9bbeed16367388b1f8186b30 bash infra/scripts/18_deploy.sh
```

Estimativa para o refresh do app com 1 instância: 8 a 10 min (boot de ~2 min 30 s medido no report 16, warm-up de 300 s e 30 s de *deregistration delay* da antiga). Não feche a aba do CloudShell enquanto ele roda.

```text
==> 0/4 Conferindo o SHA 832e7eaa6d13d38a9bbeed16367388b1f8186b30
    Imagens api, web e worker publicadas no GHCR
    docker-compose.app.yml e docker-compose.worker.yml presentes no commit
    Em produção: d7145386f3b2a20dc390c7de3e1aea1ff70e5487
    O SHA novo contém o atual: deploy para a frente
    proto2-asg-app: 1 instância(s) · proto2-asg-worker: 0 instância(s)

==> 1/4 Gravando /proto2/prod/IMAGE_TAG
    /proto2/prod/IMAGE_TAG = 832e7eaa6d13d38a9bbeed16367388b1f8186b30
    Para voltar: IMAGE_TAG=d7145386f3b2a20dc390c7de3e1aea1ff70e5487 bash infra/scripts/18_deploy.sh

==> 2/4 Disparando o instance refresh
    proto2-asg-app: refresh 7448cae4-6295-406e-a9b2-a92badf566d7
    proto2-asg-worker em 0 instâncias: a próxima já nasce com o SHA novo

==> 3/4 Acompanhando o refresh (até 30 min; disponibilidade em .../infra/.state/deploy-832e7ea-disponibilidade.log)
    01:52:08  proto2-asg-app: Pending None%
    01:52:24  proto2-asg-app: InProgress 25%
    01:57:39  proto2-asg-app: InProgress 100%
    01:58:42  proto2-asg-app: Successful 100%
    Disponibilidade durante o refresh: 380 de 380 respostas com HTTP 200

==> 4/4 Verificação
https://d650hdzjflpz8.cloudfront.net/api/health → HTTP 200 {"status":"ok","db":"ok"}
+------------+-----------------------+----------+
|   Estado   |       Instancia       |  Saude   |
+------------+-----------------------+----------+
|  InService |  i-0ee82ce74d0c12ab9  |  Healthy |
+------------+-----------------------+----------+

==> Pronto. /proto2/prod/IMAGE_TAG = 832e7eaa6d13d38a9bbeed16367388b1f8186b30
```

O refresh levou **6 min 34 s** (01:52:08 → 01:58:42 UTC), menos que a estimativa. Pelas atividades do grupo (horários de Brasília):

| Horário | O que aconteceu |
|---|---|
| 22:52:11 | Refresh `7448cae4-...` iniciado |
| 22:52:12 | Lançada a `i-0ee82ce74d0c12ab9` com o SHA novo (atividade concluída às 22:57:17, depois do boot e do warm-up de 300 s) |
| 22:57:24 | A `i-0ae58b76f0c4ab58c` (SHA antigo) sai de serviço; encerrada às 22:58:16, depois do *deregistration delay* |
| 22:58:28 | Refresh `Successful`, 100% |

A instância antiga só saiu depois de a nova estar saudável (`MinHealthyPercentage=100`). O grupo de workers estava em 0 e não foi trocado: o próximo worker lê o SHA novo no boot.

![Aba Instance refresh do proto2-asg-app: refresh 7448cae4 Successful, 100%, de 22:52:11 a 22:58:28](img/report_18_deploy_01_refresh_app.png)

![Atividades do proto2-asg-app: lançamento da i-0ee82ce74d0c12ab9 e encerramento da i-0ae58b76f0c4ab58c, ambos "in response to an instance refresh"](img/report_18_deploy_02_atividades.png)

### 4.2 Cutover da proto1

A `proto1-app` (`i-0aef26cfc5b4bbb7f`) está parada desde 2026-12-08 (report 16, seção 2). Os dois passos abaixo foram executados em 2026-12-08, depois do deploy; não afetam a sprint 2.

**1. Liberar o Elastic IP `proto1-eip`.** Um IPv4 público cobra por hora mesmo associado a uma instância parada (ARQ §13). Liberado, o endereço (o do `52-15-241-143.sslip.io`) não volta: outro cliente da AWS pode recebê-lo. O endereço público da aplicação é o da CloudFront.

```bash
read -r ALLOC_ID ASSOC_ID PUBLIC_IP < <(aws ec2 describe-addresses \
  --filters Name=tag:Name,Values=proto1-eip \
  --query 'Addresses[0].[AllocationId,AssociationId,PublicIp]' --output text)
echo "$ALLOC_ID $ASSOC_ID $PUBLIC_IP"
[ "$ASSOC_ID" = "None" ] || aws ec2 disassociate-address --association-id "$ASSOC_ID"
aws ec2 release-address --allocation-id "$ALLOC_ID"
aws ec2 describe-addresses --filters Name=tag:Name,Values=proto1-eip --query 'length(Addresses)'
```

Esperado no fim: `0`.

**2. Remover do `proto1-sg-db` a entrada 5432 do `proto1-sg-web`.** Com a `proto1-app` fora do ar, ninguém usa essa regra; o banco continua aceitando só o `proto2-sg-app` e o `proto2-sg-worker` (report 13).

```bash
SG_DB=$(aws ec2 describe-security-groups --filters Name=group-name,Values=proto1-sg-db \
  --query 'SecurityGroups[0].GroupId' --output text)
SG_WEB=$(aws ec2 describe-security-groups --filters Name=group-name,Values=proto1-sg-web \
  --query 'SecurityGroups[0].GroupId' --output text)
echo "$SG_DB $SG_WEB"
aws ec2 revoke-security-group-ingress --group-id "$SG_DB" \
  --protocol tcp --port 5432 --source-group "$SG_WEB"
aws ec2 describe-security-groups --group-ids "$SG_DB" \
  --query 'SecurityGroups[0].IpPermissions[].UserIdGroupPairs[].GroupId' --output text
```

Esperado no fim: só os IDs do `proto2-sg-app` e do `proto2-sg-worker`.

As saídas do terminal não foram guardadas; o resultado está nos prints da seção 7.4.

A instância parada, o `proto1-sg-web`, a `proto1-ec2-role`, os parâmetros `/proto1/prod/*` e a PoC da CloudFront (`proto2-cdn-poc`) saem no teardown (#26).

## 5. Equivalente via AWS CLI

```bash
export OWNER=<SeuNome>
IMAGE_TAG=<sha completo> bash infra/scripts/18_deploy.sh
# opcional: SKIP_MIGRATION_CHECK=1 (só se a API do GitHub não responder; confira as migrações à mão)
```

| Bloco | O que faz |
|---|---|
| `00_env.sh` / `lib.sh` | `export PROJECT=proto2` antes do `source`; `require_env` confere o CloudShell e o `OWNER`; `ghcr_has_tag` e `commit_has_file` (as mesmas checagens do `16_asg_app.sh`) |
| 0/4 | Checagens da seção 3: formato do SHA, imagens no GHCR, arquivos compose, migrações (`api.github.com/repos/.../compare/<novo>...<atual>`), grupos existentes e sem refresh em andamento, domínio da CloudFront |
| 1/4 | `ssm put-parameter --overwrite` em `/proto2/prod/IMAGE_TAG` (cria como `SecureString`, com tags, se ainda não existir); mostra o comando de rollback com o SHA anterior |
| 2/4 | `autoscaling start-instance-refresh --strategy Rolling --preferences '{"MinHealthyPercentage":100,"MaxHealthyPercentage":200,"SkipMatching":false}'` em cada grupo com instâncias |
| 3/4 | `describe-instance-refreshes` a cada 15 s até `Successful` (ou falha), por até 30 min, com o `curl` de disponibilidade em paralelo |
| 4/4 | `curl` em `/api/health` pela CloudFront e as instâncias do `proto2-asg-app` |

## 6. Recursos criados ou modificados

| Recurso | O que mudou |
|---|---|
| Parâmetro `/proto2/prod/IMAGE_TAG` | De `d7145386f3b2a20dc390c7de3e1aea1ff70e5487` (`dev`, report 16) para `832e7eaa6d13d38a9bbeed16367388b1f8186b30` (`main`, merge do PR #127) |
| Instâncias do `proto2-asg-app` | `i-0ae58b76f0c4ab58c` substituída por `i-0ee82ce74d0c12ab9` (refresh `7448cae4-6295-406e-a9b2-a92badf566d7`) |
| Instâncias do `proto2-asg-worker` | nenhuma (grupo em 0); a próxima sobe com o SHA novo |
| Elastic IP `proto1-eip` | Liberado |
| `proto1-sg-db` (`sg-035eab28e4158d2d8`) | Removida a entrada 5432 do `proto1-sg-web`; ficam a do `proto2-sg-app` (`sg-08c0c7801bc208a53`) e a do `proto2-sg-worker` (`sg-0cf3cbd4c92f10d5c`) |

Nenhum recurso novo é criado: o instance refresh usa o launch template e os grupos dos reports 16 e 17.

## 7. Verificação

### 7.1 Antes da AWS (feito no desenvolvimento)

| O que | Como | Resultado |
|---|---|---|
| `18_deploy.sh` | `backend/tests/integration/test_deploy_script.py`: o script roda com `aws`, `curl` e `sleep` falsos, com o bash 3.2 do macOS e o do CI. Os testes conferem a ordem (parâmetro antes do refresh), as preferências do refresh, os grupos em 0 ou inexistentes, o comando de rollback, o log de disponibilidade e as paradas (SHA inválido, imagem ou compose ausente, migração desconhecida, API do GitHub fora, refresh em andamento, refresh com falha) | ✅ 26 testes |
| Comparação de migrações | A mesma chamada e o mesmo filtro do script contra a API real do GitHub, em três cenários | ✅ da `dev` atual para um commit anterior à migração da sprint 2: aponta `20261126_6a2396e933d3_...`; do SHA no ar (`d7145386`) para a `dev` atual: 0 commits faltando (para a frente); da `dev` atual de volta ao `d7145386`: 9 commits faltando, nenhuma migração (rollback seguro) |
| Imagem `web` só HTTP | `smoke-test.sh web` (o mesmo do `images.yml`) e a imagem rodando sozinha | ✅ `GET /` → 200, `nginx -t` ok; numa rota da SPA, `X-Content-Type-Options`, `X-Frame-Options` e `Referrer-Policy` presentes; `nginx -T` mostra só `listen 80` e `X-Forwarded-Proto https` |

Não foi possível testar fora da AWS: o instance refresh em si, o comportamento do ALB durante a troca e os comandos do cutover.

### 7.2 Deploy sem indisponibilidade

Saída do bloco 3/4 (estados do refresh e o resumo da disponibilidade) e o log:

```bash
cat infra/.state/deploy-<sha7>-disponibilidade.log | awk '{print $2}' | sort | uniq -c
```

```text
    380 200
```

Esperado: todas as respostas 200. Durante a troca o ALB tem as duas instâncias saudáveis por um tempo, e a antiga só sai depois do *deregistration delay* (30 s), que deixa as requisições em andamento terminarem.

**Resultado: 380 de 380 respostas com HTTP 200**, um `curl` por segundo do início ao fim do refresh, no `/api/health` com banco, passando por CloudFront → ALB → instância. Nenhuma requisição falhou na troca de versão.

### 7.3 Versão no ar e fluxo completo

```bash
curl -s https://d650hdzjflpz8.cloudfront.net/api/health
aws autoscaling describe-instance-refreshes --auto-scaling-group-name proto2-asg-app --max-records 1 \
  --query 'InstanceRefreshes[0].[Status,PercentageComplete,StartTime,EndTime]' --output text
```

Na instância nova (Session Manager), a tag das imagens deve ser o SHA implantado:

```bash
sudo docker compose -f /opt/proto2/docker-compose.app.yml ps --format '{{.Service}} {{.Image}} {{.Status}}'
```

E pelo navegador, em `https://d650hdzjflpz8.cloudfront.net`: login, upload de uma imagem e de um vídeo curto (passa pelo worker) e logout.

`/api/health` pela CloudFront → `HTTP 200 {"status":"ok","db":"ok"}` no fim do script (seção 4.1).

Pelo navegador, depois do deploy, a aplicação abriu logada na conta do responsável, servida pela versão da `main`. O fluxo completo (cadastro, perfil, upload de imagem e logout) foi verificado na mesma infraestrutura com o SHA anterior, que tem o mesmo código (report 16, seção 7.2), e o vídeo processado pelo worker no report 17.

![Aplicação em d650hdzjflpz8.cloudfront.net depois do deploy da main, logada: Meu Drive e "0 B de 100 MB"](img/report_18_deploy_03_aplicacao.png)

### 7.4 Cutover

**Elastic IP:** o `proto1-eip` não aparece mais na lista de Elastic IPs. As duas entradas que restam não têm a tag `Name` e não estão associadas a instância (seção 10).

![Elastic IPs depois do cutover: o proto1-eip não está mais na lista](img/report_18_deploy_04_eips.png)

**`proto1-sg-db`:** duas regras de entrada, ambas PostgreSQL 5432: do `proto2-sg-app` (`sg-08c0c7801bc208a53`) e do `proto2-sg-worker` (`sg-0cf3cbd4c92f10d5c`). A do `proto1-sg-web` saiu.

![proto1-sg-db, entrada: 5432 só do proto2-sg-app e do proto2-sg-worker](img/report_18_deploy_05_sg_db.png)

## 8. Como conectar / integrar

- **Novas versões:** depois de cada PR `dev → main`, esperar o *Images* da `main` e rodar o `18_deploy.sh` com o SHA do merge commit. Avisar a equipe antes (há um só ambiente).
- **Rollback:** o script mostra, no bloco 1/4, o comando com o SHA anterior. Ele recusa sozinho um SHA que não conhece uma migração já aplicada.
- **Qual versão está no ar:** `aws ssm get-parameter --name /proto2/prod/IMAGE_TAG --with-decryption --query Parameter.Value --output text`; para ver o commit, `git show <sha>`.
- **Logs:** `aws logs tail /proto2/app --follow` (api, web e o boot de cada instância) e `aws logs tail /proto2/worker --follow`.
- **Teste de carga (#88) e validação (#89):** rodam contra a versão em produção; o SHA usado entra nas evidências.

## 9. Custos

| Item | Custo |
|---|---|
| Instância extra durante o refresh | ~10 min de uma `t3.small` por deploy (US$ 0,0208/h): menos de 1 centavo; no worker, ~10 min de uma `c7i-flex.large` se ele tiver instância |
| Instance refresh, Parameter Store padrão, API do GitHub e GHCR | gratuitos |
| Elastic IP `proto1-eip` liberado | **economiza** US$ 0,005/h (~US$ 3,60/mês) |

## 10. Problemas encontrados e soluções

| Problema | Solução |
|---|---|
| Nenhum no deploy | O script passou pelas checagens, o refresh terminou em 6 min 34 s e todas as respostas foram 200 |
| Depois do cutover, a lista de Elastic IPs mostra duas entradas sem nome (`18.226.211.85` e `77.112.239.4`), sem instância associada, com IPs privados `10.0.1.24` e `10.0.2.153` (um em cada subnet pública) | **Não são o `proto1-eip`** e não foram mexidas. A origem não foi identificada neste report: os IPs privados nas duas subnets públicas sugerem interfaces de rede de um serviço gerenciado, como os nós do ALB, mas isso não foi conferido. Antes de qualquer ação, ver a interface de rede associada (`aws ec2 describe-addresses --public-ips 18.226.211.85 77.112.239.4 --query 'Addresses[].[PublicIp,NetworkInterfaceId,NetworkInterfaceOwnerId]'`). O inventário do teardown (#26) cobre os endereços |
| A descrição do `proto1-sg-db` ainda diz "somente a partir do proto1-sg-web" | A descrição de um security group não pode ser editada depois de criado; vale o que está nas regras. O nome e a descrição saem com o grupo no teardown (#26) |

### Troubleshooting

| Sintoma | O que fazer |
|---|---|
| "Não há imagem ... no GHCR" | O workflow *Images* do commit ainda roda ou falhou (GitHub → Actions). Esperar ou corrigir; nada foi alterado |
| "O SHA em produção tem migrações que o novo não conhece" | Escolher um SHA que contenha o atual (ex.: o PR `dev → main` ainda não levou a migração para a `main`) |
| "Não foi possível comparar os commits no GitHub" | A API do GitHub aceita 60 consultas por hora sem login. Conferir à mão (`git log <novo>..<atual> -- backend/alembic/versions`) e rodar com `SKIP_MIGRATION_CHECK=1` |
| "Já existe um instance refresh em andamento" | Acompanhar com o `describe-instance-refreshes` da seção 7.3 ou cancelar: `aws autoscaling cancel-instance-refresh --auto-scaling-group-name proto2-asg-app` |
| Refresh `Failed` ou passando de 30 min | A instância nova não ficou saudável. Ver o log do boot: `aws logs tail /proto2/app --since 30m --log-stream-name-prefix user-data/` (mesma tabela da seção 10 do report 16). A instância antiga continua atendendo (MinHealthy 100%). Para voltar, rodar o script com o SHA anterior |
| `/api/health` → 503 da CloudFront depois do deploy | Ver se o grupo está em 0 pela ação agendada da noite (report 16, seção 3) |
| Respostas diferentes de 200 no log de disponibilidade | Anotar os horários e comparar com as atividades do grupo (`describe-scaling-activities`); um 502 isolado na troca indica requisição cortada na instância que saiu |

## 11. Como desfazer

- **Deploy:** rodar o script com o SHA anterior (mostrado no bloco 1/4). Um refresh em andamento pode ser cancelado com `cancel-instance-refresh`; as instâncias já trocadas ficam na versão nova até o próximo deploy.
- **Nginx e arquivos da sprint 1:** `git revert` dos commits desta issue. A sprint 1 não volta a rodar de qualquer forma: a `proto1-app` não sobe depois da migração da sprint 2 (ARQ §9.5).
- **Elastic IP:** não tem volta (o endereço volta para a AWS). Um novo EIP teria outro IP.
- **Regra do `proto1-sg-db`:** `aws ec2 authorize-security-group-ingress --group-id "$SG_DB" --protocol tcp --port 5432 --source-group "$SG_WEB"`.

## 12. Referências

- [Instance refresh do EC2 Auto Scaling](https://docs.aws.amazon.com/autoscaling/ec2/userguide/asg-instance-refresh.html)
- [Preferências do instance refresh (MinHealthyPercentage, MaxHealthyPercentage, SkipMatching)](https://docs.aws.amazon.com/autoscaling/ec2/APIReference/API_RefreshPreferences.html)
- [Deregistration delay do target group](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-target-group-attributes.html#deregistration-delay)
- [Liberar um Elastic IP](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/working-with-eips.html#using-instance-addressing-eips-releasing)
- [Comparar commits na API do GitHub](https://docs.github.com/en/rest/commits/commits#compare-two-commits)

<!-- NUNCA incluir: senhas, access keys, JWT_SECRET, DATABASE_URL completa. IDs de recursos e o Account ID podem aparecer. -->
