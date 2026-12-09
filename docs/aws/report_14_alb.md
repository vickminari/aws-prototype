# Report 14 — Application Load Balancer e target group

| Campo | Valor |
|---|---|
| Responsável | Thalys Yago |
| Issue | #83 |
| Data | 2026-12-07 |
| Projeto (AWS Settings) | `proto-tes` |
| Região | `us-east-2` (Ohio) |
| Como foi criado | Comandos do `infra/scripts/14_alb.sh` colados em blocos no CloudShell (seção 4) |
| Script relacionado | `infra/scripts/14_alb.sh` (usa `00_env.sh` e `lib.sh`, com `PROJECT=proto2`) |

## 1. Objetivo

Colocar um **Application Load Balancer** entre a CloudFront e as instâncias do app. No caminho da sprint 2, **CloudFront → ALB → instâncias do app (ASG) → RDS**, o ALB:

- distribui as requisições entre as instâncias do Auto Scaling Group do app (report 16, #85), que entram e saem do grupo sozinhas;
- verifica a saúde de cada instância pelo `GET /api/health/live` e só manda tráfego para as saudáveis. O ASG usa o mesmo health check para substituir as doentes e para o instance refresh do deploy (#87);
- aceita apenas a **nossa** distribuição CloudFront (report 15, #84). Quem chega sem o header secreto `X-Origin-Verify` recebe 403, sem alcançar as instâncias.

São criados o ALB `proto2-alb`, o target group `proto2-tg-app` e o listener HTTP:80 com a regra do header.

## 2. Pré-requisitos

- Report 01 (#17): `proto1-vpc` e as subnets públicas `proto1-public-a` e `proto1-public-b`. O script as encontra pela tag `Name`.
- Report 13 (#82): `proto2-sg-alb` (`sg-06c2cf301fb1fdb9b`), que aceita a porta 80 somente da prefix list da CloudFront.
- Report 12 (#81): parâmetro `/proto2/infra/ORIGIN_VERIFY_SECRET` (SecureString). Se ainda não existisse, o script o criaria no mesmo formato (32 bytes aleatórios em hexadecimal).
- Acesso ao projeto `proto-tes` pelo próprio login, e o CloudShell.

Não depende de instâncias: o target group nasce vazio, e quem registra as instâncias nele é o ASG do app (#85).

## 3. Decisões e configurações

### `proto2-alb`

| Configuração | Valor | Por quê |
|---|---|---|
| Tipo e esquema | Application, `internet-facing`, IPv4 | A CloudFront chega ao ALB pelo DNS público. Ser `internet-facing` não significa estar aberto: o SG só aceita a CloudFront |
| Subnets | `proto1-public-a` (us-east-2a) e `proto1-public-b` (us-east-2b) | O ALB exige pelo menos duas AZs. A subnet pública B foi criada na sprint 1 justamente para isso (report 01) e estava reservada |
| Security group | `proto2-sg-alb` | Entrada 80 só da prefix list da CloudFront; saída 80 só para o `proto2-sg-app` (report 13) |
| Idle timeout | 60 s (padrão) | Nenhuma rota da API passa disso, e o upload vai direto ao S3 (ADR-022), sem atravessar o ALB |

As subnets são **usadas sem alteração**, por isso continuam com `Project=proto1` (ADR-019).

### Listener HTTP:80

| Ordem | Condição | Ação |
|---|---|---|
| Prioridade 1 | Header `X-Origin-Verify` igual ao segredo de `/proto2/infra/ORIGIN_VERIFY_SECRET` | *Forward* para `proto2-tg-app` |
| Padrão | Qualquer outra requisição | Resposta fixa **403**, `text/plain`, "Acesso direto nao permitido" |

O listener é **HTTP**, não HTTPS: o HTTPS termina na CloudFront, com o certificado `*.cloudfront.net` (ADR-020). O trecho CloudFront → ALB fica dentro da rede da AWS.

### `proto2-tg-app`

| Configuração | Valor | Por quê |
|---|---|---|
| Protocolo e porta | HTTP:80 | O Nginx de cada instância do app escuta na 80 (o `proto2-sg-app` só aceita o ALB nessa porta) |
| Tipo de alvo | `instance` | O ASG registra as instâncias pelo ID |
| Health check | `GET /api/health/live`, na porta do tráfego | Rota que **não consulta o banco** (ADR-027) |
| Intervalo / timeout | 15 s / 5 s | Detecta uma instância doente em cerca de 45 s, sem excesso de requisições |
| Limiares | 2 sucessos para entrar, 3 falhas para sair | Uma instância nova recebe tráfego em ~30 s; uma falha isolada não a tira do grupo |
| Código esperado | `200` | Um redirecionamento (301) ou erro conta como falha |
| Deregistration delay | 30 s (padrão: 300 s) | No instance refresh e no scale-in, a instância que sai termina as requisições em andamento sem atrasar a troca. As requisições da API são curtas |
| Stickiness | Desligada | A sessão fica no cookie JWT (ADR-010), não na instância; qualquer instância atende qualquer requisição |

### Convenções

- Nomes com o prefixo `proto2-`; tags `Name`, `Project=proto2` e `Owner=Thalys` no ALB, no target group, no listener (`proto2-alb-http`) e na regra (`proto2-alb-origin-verify`).
- O valor do segredo **nunca é impresso**: o script o lê da Parameter Store direto para a condição da regra, e as consultas de verificação mostram só o nome do header. Ele também não aparece neste report nem nos prints.
- O script confere se o segredo tem só caracteres hexadecimais e no máximo 128 caracteres: é o limite da condição de header do ALB, que trata `*` e `?` como curingas.

### Por que o health check não consulta o banco

O `/api/health` da sprint 1 faz um `SELECT 1` no RDS. Se fosse o health check do ALB, uma oscilação do banco deixaria **todas** as instâncias não saudáveis ao mesmo tempo. O ALB ficaria sem destino, e o ASG passaria a substituir instâncias em loop, sem resolver nada.

O `/api/health/live` responde `{"status":"ok"}` sem tocar no banco. Uma instância que perdeu o banco continua no grupo e devolve 503 só nas rotas que usam o banco (ADR-027). O `/api/health` com banco continua existindo para diagnóstico e smoke test.

### Por que o header secreto

O SG aceita a prefix list `com.amazonaws.global.cloudfront.origin-facing`, que contém os IPs de **todas** as distribuições CloudFront, inclusive as de outras contas. Sem uma segunda barreira, qualquer pessoa poderia criar uma distribuição apontando para o nosso ALB e contornar a nossa (e as políticas dela).

A nossa distribuição (#84) envia `X-Origin-Verify: <segredo>` em toda requisição à origem, e só ela conhece o valor. O listener encaminha apenas o que traz o header certo; o resto recebe 403 e nem chega às instâncias. É o mecanismo recomendado pela AWS para restringir um ALB à CloudFront (seção 12).

## 4. Passo a passo

O ALB foi criado no CloudShell do projeto `proto-tes` com os comandos do `14_alb.sh`, colados em blocos, na mesma ordem do script. Depois, o resultado foi conferido no console (ARQ §10.5).

Preparação: o repositório (branch `dev`) e as variáveis do script.

```bash
cd ~/aws-prototype && git fetch origin && git switch dev && git pull --ff-only
unset PROJECT
export PROJECT=proto2 OWNER=Thalys AWS_PAGER=""
source infra/scripts/00_env.sh
source infra/scripts/lib.sh
# No terminal, o fail() do lib.sh faz exit e encerraria a sessão do CloudShell;
# redefinido só para a execução manual, ele avisa o erro e mantém a sessão.
fail() { printf '\n*** ERRO: %s — PARE AQUI ***\n' "$*" >&2; return 1; }
# Mesma função do script: tags no formato do ELBv2
elb_tags() { printf 'Key=Name,Value=%s Key=Project,Value=%s Key=Owner,Value=%s' "$1" "${PROJECT}" "${OWNER}"; }
require_env
```

```text
AMBIENTE OK · projeto proto2 · owner Thalys · região us-east-2
```

Em seguida, os blocos 0/6 a 4/6 do script, um por vez, conferindo a saída de cada um antes do próximo (2026-12-07):

```text
# 0/6 Recursos existentes (só leitura)
    VPC_ID=vpc-0e3944afb658f063f
    SUBNET_PUBLIC_A_ID=subnet-020460f423e4aa900
    SUBNET_PUBLIC_B_ID=subnet-030019050f42c15e0
    SG_ALB_ID=sg-06c2cf301fb1fdb9b
    proto2-alb: ainda não existe (ok)
    proto2-tg-app: ainda não existe (ok)
------------------------------------------------------------------
|                          GetParameter                          |
+-------------------------------------+---------------+----------+
|                Nome                 |     Tipo      | Versao   |
+-------------------------------------+---------------+----------+
|  /proto2/infra/ORIGIN_VERIFY_SECRET |  SecureString |  1       |
+-------------------------------------+---------------+----------+

# 1/6 Target group
    TG_APP_ARN=arn:aws:elasticloadbalancing:us-east-2:490711050705:targetgroup/proto2-tg-app/4501e6a66fc351c1
    deregistration 30 s e sem stickiness: ok

# 2/6 ALB (o wait levou alguns minutos até o estado active)
    ALB_ARN=arn:aws:elasticloadbalancing:us-east-2:490711050705:loadbalancer/app/proto2-alb/aa5a51fb3028d613
    aguardando o ALB ficar ativo...
    ALB ativo
    ALB_DNS=proto2-alb-516917016.us-east-2.elb.amazonaws.com

# 3/6 e 4/6 Listener (403 padrão) e regra do header
    LISTENER_ARN=arn:aws:elasticloadbalancing:us-east-2:490711050705:listener/app/proto2-alb/aa5a51fb3028d613/b30dc47c16bd6d74
    RULE_ARN=arn:aws:elasticloadbalancing:us-east-2:490711050705:listener-rule/app/proto2-alb/aa5a51fb3028d613/b30dc47c16bd6d74/c1a807c1324d6c23
```

Os blocos 5/6 e 6/6 (verificação) e o teste de acesso estão na seção 7.

No console, em **EC2 → Load Balancers** e **EC2 → Target Groups**:

![proto2-alb: Application, internet-facing, Active, IPv4, na proto1-vpc, nas subnets públicas A e B (us-east-2a e us-east-2b), com o DNS usado pela CloudFront](img/report_14_alb_detalhes.png)

![Listener HTTP:80: ação padrão 403 "Acesso direto nao permitido" (text/plain) e 2 regras, a de prioridade 1 pelo header e a padrão (detalhe na tabela de regras da seção 7)](img/report_14_listener_regras.png)

![proto2-tg-app, health check: HTTP /api/health/live, intervalo 15 s, timeout 5 s, 2 sucessos, 3 falhas, código 200](img/report_14_tg_health_check.png)

![proto2-tg-app, atributos: deregistration delay de 30 s e stickiness desligada](img/report_14_tg_atributos.png)

![proto2-tg-app, alvos: nenhum registrado até o ASG do app (#85)](img/report_14_tg_alvos.png)

![proto2-alb, tags: Name, Project=proto2, Owner=Thalys](img/report_14_alb_tags.png)

## 5. Equivalente via AWS CLI

O script cria o target group, o ALB, o listener e a regra, e aborta se o `proto2-alb` ou o `proto2-tg-app` já existir.

```bash
export OWNER=<SeuNome>
bash infra/scripts/14_alb.sh
```

| Bloco | O que faz |
|---|---|
| `00_env.sh` / `lib.sh` | `export PROJECT=proto2` antes do `source`; `require_env` confere o CloudShell e o `OWNER` |
| 0/6 | Localiza a `proto1-vpc`, as duas subnets públicas e o `proto2-sg-alb`; aborta se o ALB ou o target group já existir; cria o segredo só se ele faltar e confere o formato |
| 1/6 | `create-target-group` com o health check; `modify-target-group-attributes` (deregistration 30 s, sem stickiness) |
| 2/6 | `create-load-balancer` nas duas subnets com o SG; `wait load-balancer-available`; lê o DNS |
| 3/6 | `create-listener` HTTP:80 com a ação padrão 403 fixa |
| 4/6 | Lê o segredo e faz `create-rule` de prioridade 1 (header → *forward*) |
| 5/6 | `describe-load-balancers`, `describe-target-groups`, `describe-target-group-attributes` e `describe-rules`, sem mostrar o valor do header |
| 6/6 | `describe-target-health` (vazio até a #85) |

Os identificadores ficam em `infra/.state/outputs.env` (`TG_APP_ARN`, `ALB_ARN`, `ALB_DNS`, `LISTENER_ARN`, `RULE_ARN`), fora do Git.

## 6. Recursos criados

| Recurso | Nome | ID / ARN | Tags |
|---|---|---|---|
| Application Load Balancer | `proto2-alb` | `arn:aws:elasticloadbalancing:us-east-2:490711050705:loadbalancer/app/proto2-alb/aa5a51fb3028d613` | `Project=proto2`, `Owner=Thalys` |
| Target group | `proto2-tg-app` | `arn:aws:elasticloadbalancing:us-east-2:490711050705:targetgroup/proto2-tg-app/4501e6a66fc351c1` | `Project=proto2`, `Owner=Thalys` |
| Listener HTTP:80 | `proto2-alb-http` | `...:listener/app/proto2-alb/aa5a51fb3028d613/b30dc47c16bd6d74` | `Project=proto2`, `Owner=Thalys` |
| Regra do listener (prioridade 1) | `proto2-alb-origin-verify` | `...:listener-rule/app/proto2-alb/aa5a51fb3028d613/b30dc47c16bd6d74/c1a807c1324d6c23` | `Project=proto2`, `Owner=Thalys` |

DNS do ALB: `proto2-alb-516917016.us-east-2.elb.amazonaws.com` (é a origem da CloudFront, #84).

Usados sem alteração: `proto1-vpc` (`vpc-0e3944afb658f063f`), `proto1-public-a` (`subnet-020460f423e4aa900`), `proto1-public-b` (`subnet-030019050f42c15e0`), `proto2-sg-alb` (`sg-06c2cf301fb1fdb9b`) e o parâmetro `/proto2/infra/ORIGIN_VERIFY_SECRET`.

## 7. Verificação

Executado no CloudShell em 2026-12-07.

**ALB e target group** (saída do bloco 5/6):

```json
{
    "Nome": "proto2-alb",
    "Estado": "active",
    "Esquema": "internet-facing",
    "DNS": "proto2-alb-516917016.us-east-2.elb.amazonaws.com",
    "SG": "sg-06c2cf301fb1fdb9b",
    "Subnets": "us-east-2a=subnet-020460f423e4aa900, us-east-2b=subnet-030019050f42c15e0"
}
{
    "Nome": "proto2-tg-app",
    "Protocolo": "HTTP",
    "Porta": 80,
    "Tipo": "instance",
    "HealthCheck": "/api/health/live",
    "Intervalo": 15,
    "Timeout": 5,
    "Saudavel": 2,
    "NaoSaudavel": 3,
    "Codigo": "200",
    "ALB": 1
}
```

```text
---------------------------------------------------
|          DescribeTargetGroupAttributes          |
+----------------------------------------+--------+
|                   Key                  | Value  |
+----------------------------------------+--------+
|  deregistration_delay.timeout_seconds  |  30    |
|  stickiness.enabled                    |  false |
+----------------------------------------+--------+
--------------------------------------------------------------------------------
|                                 DescribeRules                                |
+----------------+--------------+------------------+--------------+------------+
|      Acao      |  Condicao    |     Header       | Prioridade   | Resposta   |
+----------------+--------------+------------------+--------------+------------+
|  forward       |  http-header |  X-Origin-Verify |  1           |  None      |
|  fixed-response|  None        |  None            |  default     |  403       |
+----------------+--------------+------------------+--------------+------------+
```

**Saúde dos alvos** (bloco 6/6): `describe-target-health` voltou vazio, porque nenhuma instância está registrada ainda. As instâncias aparecem como `healthy` depois da #85.

### Teste de acesso

O ALB tem duas barreiras: o **SG** (só a CloudFront) e o **listener** (só quem tem o header). O CloudShell não está na prefix list da CloudFront, então é barrado já pelo SG. Para provar também a segunda barreira, o `proto2-sg-alb` recebeu uma regra **temporária** de entrada 80 só para o IP público do CloudShell (`/32`), removida logo depois do teste:

```bash
# 1. Sem regra temporária: o SG barra
curl -s -o /dev/null -w 'HTTP %{http_code}\n' --max-time 10 "http://${ALB_DNS}/"

# 2. Regra temporária só para o IP do CloudShell
MY_IP="$(curl -s https://checkip.amazonaws.com)"
aws ec2 authorize-security-group-ingress --group-id "${SG_ALB_ID}" --ip-permissions \
  "[{\"IpProtocol\":\"tcp\",\"FromPort\":80,\"ToPort\":80,\"IpRanges\":[{\"CidrIp\":\"${MY_IP}/32\",\"Description\":\"TEMPORARIO teste do report 14\"}]}]"
curl -s -w '\nsem header: HTTP %{http_code}\n' --max-time 10 "http://${ALB_DNS}/api/health/live"
curl -s -o /dev/null -w 'com header: HTTP %{http_code}\n' --max-time 10 \
  -H "X-Origin-Verify: ${ORIGIN_SECRET}" "http://${ALB_DNS}/api/health/live"

# 3. Remoção da regra temporária e conferência do SG
aws ec2 revoke-security-group-ingress --group-id "${SG_ALB_ID}" --ip-permissions \
  "[{\"IpProtocol\":\"tcp\",\"FromPort\":80,\"ToPort\":80,\"IpRanges\":[{\"CidrIp\":\"${MY_IP}/32\"}]}]"
aws ec2 describe-security-groups --group-ids "${SG_ALB_ID}" \
  --query 'SecurityGroups[0].IpPermissions[].{Porta:FromPort,CIDR:IpRanges[].CidrIp|join(`,`,@),PrefixList:PrefixListIds[].PrefixListId|join(`,`,@)}' --output table
```

O `ORIGIN_SECRET` foi lido da Parameter Store para uma variável, sem aparecer na tela, e apagado com `unset` no fim.

```text
    direto, sem regra temporária: HTTP 000 (000 = sem resposta)
    regra temporária adicionada
Acesso direto nao permitido
    sem header: HTTP 403
    com header: HTTP 503 (503 = encaminhou, ainda sem instâncias)
    regra temporária REMOVIDA
----------------------------------
|     DescribeSecurityGroups     |
+------+---------+---------------+
| CIDR |  Porta  |  PrefixList   |
+------+---------+---------------+
|      |  80     |  pl-b6a144df  |
+------+---------+---------------+
```

Conferência:

| Verificação | Esperado | Obtido |
|---|---|---|
| ALB | `active`, `internet-facing`, duas AZs, `proto2-sg-alb` | ✅ us-east-2a e us-east-2b, `sg-06c2cf301fb1fdb9b` |
| Target group | HTTP:80, `instance`, `/api/health/live`, 15 s / 5 s, 2 / 3, `200`, ligado ao ALB | ✅ Todos os valores; `ALB: 1` |
| Atributos | Deregistration 30 s, sem stickiness | ✅ `30`, `false` |
| Regras | Prioridade 1 pelo header → *forward*; padrão → 403 | ✅ |
| Alvos | Nenhum até a #85 | ✅ Vazio |
| Acesso direto, fora da CloudFront | Timeout (SG) | ✅ `HTTP 000` após 10 s |
| Passando pelo SG, sem o header | 403 do listener, sem chegar às instâncias | ✅ `403` "Acesso direto nao permitido" |
| Passando pelo SG, com o header | Encaminhado ao `proto2-tg-app`; sem alvos, o ALB responde 503 | ✅ `503` |
| SG depois do teste | Só a prefix list da CloudFront | ✅ Só `pl-b6a144df`, sem CIDR |

O 503 com o header mostra que a regra encaminhou a requisição ao target group. Se a regra não tivesse casado, a resposta seria de novo o 403 da ação padrão.

### Verificações que dependem das próximas issues

| Verificação | Depende de | Situação |
|---|---|---|
| Instâncias do app `healthy` no `proto2-tg-app` | ASG do app (#85) | ✅ 2026-12-08 (report 16, seção 7.2) |
| Aplicação respondendo pela CloudFront, com o header enviado por ela | CloudFront final (#84) | ✅ 2026-12-08 (report 16, seção 7.2) |

## 8. Como conectar / integrar

- **CloudFront (report 15, #84):** origem = `proto2-alb-516917016.us-east-2.elb.amazonaws.com`, protocolo **HTTP only**, porta 80, com o header customizado `X-Origin-Verify` cujo valor é lido de `/proto2/infra/ORIGIN_VERIFY_SECRET`:

  ```bash
  aws ssm get-parameter --name /proto2/infra/ORIGIN_VERIFY_SECRET --with-decryption --query Parameter.Value --output text
  ```

- **ASG do app (report 16, #85):** `create-auto-scaling-group --target-group-arns <TG_APP_ARN>` e health check do tipo `ELB` (ARQ §8.17). O ARN pode ser buscado pelo nome:

  ```bash
  aws elbv2 describe-target-groups --names proto2-tg-app --query 'TargetGroups[0].TargetGroupArn' --output text
  ```

- **Nginx das instâncias (#85):** atrás do ALB, o Nginx precisa rodar no **modo HTTP**, sem certificado (`frontend/nginx/http.conf`). No modo com certificado da sprint 1 (`http-redirect.conf`), a porta 80 só atende `= /api/health` e redireciona o resto para HTTPS. O `/api/health/live` receberia 301, e a instância nunca ficaria `healthy`, porque o target group só aceita 200.
- **Deploy (report 18, #87):** o instance refresh só encerra a instância antiga quando a nova passa neste health check. O deregistration delay de 30 s é o tempo que a instância que sai tem para terminar as requisições em andamento.

> Ao abrir o ALB pelo navegador, sem a CloudFront, a conexão não responde: é o SG funcionando. Para testar a aplicação, use o endereço da CloudFront depois da #84.

## 9. Custos

| Item | Preço (us-east-2) | No período da sprint |
|---|---|---|
| ALB | US$ 0,0225/h + LCU (tráfego baixo, ~1 LCU) | ~US$ 12 (ARQ §13) |
| IPv4 públicos do ALB | US$ 0,005/h cada; um por AZ (2) | ~US$ 3 |

Coberto pelos créditos do plano gratuito (report 09). O ALB cobra por hora mesmo sem instâncias, por isso entra no teardown (#26) logo depois da apresentação.

## 10. Problemas encontrados e soluções

| Problema | Solução |
|---|---|
| A verificação da issue pede "requisição sem o header → 403", mas o CloudShell é barrado antes, pelo SG (timeout). Pela CloudFront também não dá para ver o 403, porque ela sempre envia o header | Regra temporária no `proto2-sg-alb` só para o IP do CloudShell (`/32`), teste sem e com o header, remoção da regra e conferência de que o SG voltou a ter só a prefix list (seção 7) |
| O `aws elbv2 wait load-balancer-available` ficou alguns minutos sem mostrar nada, e pareceu travado | É o tempo normal de provisionamento do ALB: o comando consulta o estado a cada 15 s e desiste sozinho depois de 10 min. O estado pode ser acompanhado no console (*Provisioning* → *Active*) |

## 11. Como desfazer

Se o script parar no meio (ex.: sessão do CloudShell expirada), o ALB ou o target group já criado faz a próxima execução abortar no bloco 0/6. Para recomeçar, desfaça o que foi criado na ordem abaixo e rode de novo.

Ordem (o report 08 consolida o teardown dos dois protótipos):

1. Antes, a CloudFront (#84) e o ASG do app (#85), que usam o ALB e o target group.
2. Apagar o ALB (apaga junto o listener e a regra) e esperar:

   ```bash
   aws elbv2 delete-load-balancer --load-balancer-arn "${ALB_ARN}"
   aws elbv2 wait load-balancers-deleted --load-balancer-arns "${ALB_ARN}"
   ```

3. Apagar o target group (só depois do ALB, que o referencia):

   ```bash
   aws elbv2 delete-target-group --target-group-arn "${TG_APP_ARN}"
   ```

As variáveis vêm do `infra/.state/outputs.env` (`source infra/.state/outputs.env`) ou são buscadas pelo nome (`describe-load-balancers --names proto2-alb`, `describe-target-groups --names proto2-tg-app`). O `proto2-sg-alb` só pode ser apagado depois do ALB (report 13, seção 11). O parâmetro do segredo é removido com os demais `/proto2/` (report 12).

## 12. Referências

- [O que é um Application Load Balancer](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/introduction.html)
- [Target groups e health checks](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)
- [Atributos do target group (deregistration delay, stickiness)](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-target-group-attributes.html)
- [Regras do listener e condição de header HTTP](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/rule-condition-types.html)
- [Restringir o acesso a Application Load Balancers pela CloudFront](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/restrict-access-to-load-balancer.html)
- [Preços do Elastic Load Balancing](https://aws.amazon.com/elasticloadbalancing/pricing/)
