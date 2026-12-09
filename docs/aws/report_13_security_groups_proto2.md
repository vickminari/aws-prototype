# Report 13 — Security groups da sprint 2 e acesso ao RDS

| Campo | Valor |
|---|---|
| Responsável | Thalys Yago |
| Issue | #82 |
| Data | 2026-12-04 |
| Projeto (AWS Settings) | `proto-tes` |
| Região | `us-east-2` (Ohio) |
| Como foi criado | Script `infra/scripts/13_security_groups.sh` no CloudShell (seção 4) |
| Script relacionado | `infra/scripts/13_security_groups.sh` (usa `00_env.sh` e `lib.sh`, com `PROJECT=proto2`) |

## 1. Objetivo

Definir quem fala com quem no caminho novo da sprint 2: **CloudFront → ALB → instâncias do app → RDS**, mais os workers, que só fazem conexões de saída. São três security groups (SG) novos e uma mudança no SG do banco:

- **`proto2-sg-alb`** fica no Application Load Balancer (report 14, #83): aceita HTTP **somente das bordas da CloudFront** e só encaminha para as instâncias do app.
- **`proto2-sg-app`** fica nas instâncias do Auto Scaling do app (report 16, #85): aceita HTTP **somente do ALB**.
- **`proto2-sg-worker`** fica nas instâncias do Auto Scaling de workers (report 17, #86): **não aceita nenhuma conexão de entrada**.
- **`proto1-sg-db`** (RDS, criado no report 02) passa a aceitar o PostgreSQL também do app e dos workers da sprint 2.

## 2. Pré-requisitos

- Report 01 (#17): `proto1-vpc` (`vpc-0e3944afb658f063f`). O script a encontra pela tag `Name`.
- Report 02 (#18): `proto1-sg-db` (`sg-035eab28e4158d2d8`). O script o encontra pelo nome, dentro da `proto1-vpc`.
- Report 09 (#63): `PROJECT` configurável no `00_env.sh` e `retag_as_proto2` no `lib.sh`.
- Acesso ao projeto `proto-tes` pelo próprio login, e o CloudShell.

Nenhum recurso da sprint 2 é pré-requisito: os SGs vêm antes do ALB (#83) e dos Auto Scaling Groups (#85, #86), que os recebem na criação.

## 3. Decisões e configurações

### `proto2-sg-alb` (ALB)

| Direção | Protocolo/porta | Origem/destino | Por quê |
|---|---|---|---|
| Entrada | TCP 80 | prefix list gerenciada **`com.amazonaws.global.cloudfront.origin-facing`** | Só a CloudFront alcança o ALB (detalhes abaixo). HTTP porque o TLS termina na CloudFront (ADR-020) |
| Saída | TCP 80 | **`proto2-sg-app`** | O único destino do ALB são as instâncias do app (tráfego e health check). A regra padrão (tudo para `0.0.0.0/0`) é removida |

### `proto2-sg-app` (instâncias do ASG do app)

| Direção | Protocolo/porta | Origem/destino | Por quê |
|---|---|---|---|
| Entrada | TCP 80 | **`proto2-sg-alb`** | Só o ALB fala com o Nginx. A instância está em subnet pública (ADR-026), mas nenhuma porta fica aberta para a internet |
| Entrada | TCP 22 (SSH) | **não liberada** | Acesso administrativo pelo Session Manager (ADR-004) |
| Saída | Todos | `0.0.0.0/0` (regra padrão) | GHCR e GitHub (imagens e repositório), SQS, SSM, CloudWatch, S3 (pelo endpoint gateway) e RDS |

### `proto2-sg-worker` (instâncias do ASG de workers)

| Direção | Protocolo/porta | Origem/destino | Por quê |
|---|---|---|---|
| Entrada | — | **nenhuma** | O worker busca as mensagens na fila (*pull*, ADR-021) e não recebe conexões |
| Saída | Todos | `0.0.0.0/0` (regra padrão) | SQS, S3 (endpoint), RDS, GHCR, SSM e CloudWatch |

### `proto1-sg-db` (RDS) — **modificado**

| Direção | Protocolo/porta | Origem | Por quê |
|---|---|---|---|
| Entrada | TCP 5432 | `proto1-sg-web` | Sprint 1 (report 02). **Continua até o cutover (#87)**, que para a `proto1-app` e remove esta regra |
| Entrada | TCP 5432 | **`proto2-sg-app`** | **Nova.** A API grava usuários, arquivos e metadados |
| Entrada | TCP 5432 | **`proto2-sg-worker`** | **Nova.** O worker grava o status, os metadados e as versões dos vídeos |
| Saída | Todos | regra padrão | O banco só responde a conexões (SG *stateful*) |

### Convenções

| Configuração | Valor | Por quê |
|---|---|---|
| VPC | `proto1-vpc` (intocada) | Os SGs pertencem à VPC da sprint 1, reaproveitada (ARQ §8.2) |
| Tags dos SGs novos | `Name`, `Project=proto2`, `Owner=Thalys` | Recurso novo da sprint 2 (ADR-019) |
| Tags do `proto1-sg-db` | `Name` mantido, `Project=proto2`, `PreviousProject=proto1`, `Owner=Thalys` | Recurso modificado: o nome continua `proto1-*` e as tags mostram a mudança (ADR-019, `retag_as_proto2`) |
| Descrição das regras | Em toda regra, sem acentos | O console mostra o motivo de cada regra; a AWS só aceita ASCII nas descrições |

### Por que o ALB não fica aberto para a internet inteira

Com o ALB em `0.0.0.0/0`, qualquer pessoa poderia chamar o endereço `proto2-alb-...elb.amazonaws.com` direto e **contornar a CloudFront**: o acesso seria por HTTP puro (o TLS fica na CloudFront), sem o HSTS da *response headers policy* e fora da origem confiável do CSRF (`https://<dist>.cloudfront.net`). Por isso o acesso direto ao ALB é barrado em duas camadas:

1. **Rede (este report):** a entrada do `proto2-sg-alb` aceita só a prefix list `com.amazonaws.global.cloudfront.origin-facing`, a lista de IPs que as bordas da CloudFront usam para falar com as origens. A AWS mantém essa lista atualizada; o SG acompanha sem nenhuma edição.
2. **Aplicação (report 14, #83):** o listener do ALB só encaminha a requisição que traz o header `X-Origin-Verify` com o segredo de `/proto2/infra/ORIGIN_VERIFY_SECRET`; sem ele, responde 403.

A prefix list sozinha não basta: ela contém os IPs da CloudFront inteira, então uma distribuição de **outra conta** também passaria pelo SG. O header secreto garante que é a nossa distribuição (ARQ §8.15).

**Peso na cota:** uma regra que usa prefix list conta na cota do SG pelo *peso* da lista, e não como uma regra só. A lista de origem da CloudFront pesa **55**, e o limite padrão é de 60 regras de entrada por SG. Por isso o `proto2-sg-alb` é dedicado e não recebe outras regras de entrada. Listas gerenciadas pela AWS não informam o `MaxEntries` no `describe-managed-prefix-lists` (a resposta é `None`); o script mostra quantos blocos de IP a lista tem no momento (seção 4).

### Por que a saída do ALB é restrita

Todo SG nasce com a saída liberada para `0.0.0.0/0`. O ALB, porém, só precisa alcançar as instâncias do app na porta 80, tanto para encaminhar as requisições quanto para o health check (`/api/health/live`, report 14). O script remove a regra padrão e deixa só TCP 80 para o `proto2-sg-app`: mínimo privilégio também na saída, e a regra deixa explícito o caminho ALB → app. A resposta ao navegador não precisa de regra de saída, porque o SG é *stateful* (report 02, seção 3).

### Por que o worker não tem entrada

O worker não é um servidor: ele **pergunta** à fila se há trabalho (long polling no SQS) e abre conexões de saída para o S3, o RDS, o GHCR e o SSM. Ninguém precisa iniciar uma conexão com ele, nem mesmo um balanceador (ADR-021 descartou o segundo load balancer). Sem nenhuma regra de entrada, não há porta para atacar, e o acesso administrativo, quando necessário, é pelo Session Manager, que também não usa porta de entrada.

### Referência a SG, não a IP

Como na sprint 1, as regras entre componentes apontam para SGs, não para IPs. Isso é **obrigatório** com Auto Scaling: as instâncias nascem e morrem com IPs diferentes, e toda instância lançada pelo launch template com o `proto2-sg-app` passa a falar com o RDS sem editar o `proto1-sg-db`.

## 4. Passo a passo

Os SGs foram criados no CloudShell do projeto `proto-tes` com os comandos do `13_security_groups.sh`, colados em blocos, na mesma ordem do script (blocos 0/6 a 6/6). Depois, o resultado foi conferido no console (ARQ §10.5).

Preparação: o repositório (branch `dev`, que já tem o `00_env.sh` e o `lib.sh` da #63) e as variáveis do script.

```bash
cd ~/aws-prototype && git switch dev && git pull --ff-only
export PROJECT=proto2 OWNER=Thalys AWS_PAGER=""   # AWS_PAGER vazio: sem o paginador (report 02, seção 10)
source infra/scripts/00_env.sh
source infra/scripts/lib.sh
# No terminal, o fail() do lib.sh faz exit e encerraria a sessão do CloudShell;
# redefinido só para a execução manual, ele avisa o erro e mantém a sessão.
fail() { printf '\n*** ERRO: %s — PARE AQUI ***\n' "$*" >&2; return 1; }
require_env
```

```text
AMBIENTE OK · projeto proto2 · owner Thalys · região us-east-2
```

Em seguida, os blocos 1/6 a 5/6 do script, um por vez, conferindo a saída de cada um antes do próximo (2026-12-04):

```text
# 1/6 Recursos existentes (só leitura)
    VPC_ID=vpc-0e3944afb658f063f
    SG_DB_ID=sg-035eab28e4158d2d8
    CF_PREFIX_LIST_ID=pl-b6a144df
    Prefix list pl-b6a144df: 52 blocos de IP hoje (a regra pesa 55 na cota do SG)
    proto2-sg-alb: ainda não existe (ok)
    proto2-sg-app: ainda não existe (ok)
    proto2-sg-worker: ainda não existe (ok)

# 2/6 Criação dos SGs
    SG_ALB_ID=sg-06c2cf301fb1fdb9b
    SG_APP_ID=sg-08c0c7801bc208a53
    SG_WORKER_ID=sg-0cf3cbd4c92f10d5c

# 3/6 Regras do proto2-sg-alb
    entrada 80 da CloudFront: ok
    saída padrão removida: ok
    saída 80 para o proto2-sg-app: ok

# 4/6 e 5/6 Regra do proto2-sg-app, proto1-sg-db e retag
    entrada 80 do ALB no proto2-sg-app: ok
    5432 do app e do worker no proto1-sg-db: ok
==> sg-035eab28e4158d2d8 marcado como Project=proto2 (PreviousProject=proto1)
```

O bloco 6/6 (verificação) está na seção 7.

No console, em **EC2 → Security Groups** (filtro `proto`), os quatro SGs aparecem na `proto1-vpc` com as regras da seção 3:

![Lista dos security groups da sprint 2 e do proto1-sg-db](img/report_13_lista.png)

![proto2-sg-alb, entrada: HTTP 80 somente da prefix list da CloudFront (pl-b6a144df)](img/report_13_sg_alb_entrada.png)

![proto2-sg-alb, saída: HTTP 80 somente para o proto2-sg-app; a regra padrão para 0.0.0.0/0 não existe mais](img/report_13_sg_alb_saida.png)

![proto2-sg-app: entrada 80 somente do proto2-sg-alb](img/report_13_sg_app.png)

![proto2-sg-worker: nenhuma regra de entrada](img/report_13_sg_worker.png)

![proto1-sg-db, entrada: PostgreSQL 5432 do proto2-sg-app, do proto2-sg-worker e do proto1-sg-web (sprint 1, sai no cutover)](img/report_13_sg_db_entrada.png)

![proto1-sg-db, tags: Name mantido, Project=proto2, PreviousProject=proto1, Owner=Thalys](img/report_13_sg_db_tags.png)

## 5. Equivalente via AWS CLI

O script cria os três SGs, ajusta o `proto1-sg-db` e aborta se algum `proto2-sg-*` já existir.

```bash
export OWNER=<SeuNome>
bash infra/scripts/13_security_groups.sh
```

| Bloco | O que faz |
|---|---|
| `00_env.sh` / `lib.sh` | `export PROJECT=proto2` antes do `source` (os SGs novos recebem `Project=proto2` pelo `tag_spec`); `require_env` confere o CloudShell e o `OWNER` |
| 0/6 | Localiza a `proto1-vpc`, o `proto1-sg-db` e a prefix list da CloudFront; mostra quantos blocos de IP a lista tem; aborta se algum `proto2-sg-*` já existir |
| 1/6 | `create-security-group` dos três SGs, ainda sem regras (o ALB e o app se referenciam, então os dois IDs precisam existir antes das regras) |
| 2/6 | `proto2-sg-alb`: entrada 80 da prefix list; `revoke-security-group-egress` da regra padrão; saída 80 para o `proto2-sg-app` |
| 3/6 | `proto2-sg-app`: entrada 80 do `proto2-sg-alb` |
| 4/6 | `proto2-sg-worker`: nada a fazer (sem entrada, saída padrão) |
| 5/6 | `proto1-sg-db`: entrada 5432 do `proto2-sg-app` e do `proto2-sg-worker`; `retag_as_proto2` |
| 6/6 | `describe-security-groups` com entrada, saída e tags dos quatro SGs |

Os IDs ficam em `infra/.state/outputs.env` (`SG_ALB_ID`, `SG_APP_ID`, `SG_WORKER_ID`, `SG_DB_ID`, `CF_PREFIX_LIST_ID`), fora do Git, para os scripts do ALB (#83) e dos Auto Scaling Groups (#85, #86).

## 6. Recursos criados

| Recurso | Nome | ID | Tags |
|---|---|---|---|
| Security group do ALB | `proto2-sg-alb` | `sg-06c2cf301fb1fdb9b` | `Project=proto2`, `Owner=Thalys` |
| Security group do app | `proto2-sg-app` | `sg-08c0c7801bc208a53` | `Project=proto2`, `Owner=Thalys` |
| Security group dos workers | `proto2-sg-worker` | `sg-0cf3cbd4c92f10d5c` | `Project=proto2`, `Owner=Thalys` |

**Modificado:**

| Recurso | Nome | ID | Mudança | Tags |
|---|---|---|---|---|
| Security group do RDS | `proto1-sg-db` | `sg-035eab28e4158d2d8` | Entrada 5432 do `proto2-sg-app` e do `proto2-sg-worker` | `Project=proto2`, `PreviousProject=proto1`, `Owner=Thalys` |

Todos na VPC `proto1-vpc` (`vpc-0e3944afb658f063f`). Prefix list usada: `com.amazonaws.global.cloudfront.origin-facing` (`pl-b6a144df`).

## 7. Verificação

Executado no CloudShell em 2026-12-04.

**Regras e tags** (saída do bloco 6/6 do script):

```json
[
    {
        "Nome": "proto1-sg-db",
        "ID": "sg-035eab28e4158d2d8",
        "Entrada": [
            {
                "Protocolo": "tcp",
                "Porta": 5432,
                "Origem_CIDR": "",
                "Origem_SG": "sg-09b1318a081965dfc,sg-08c0c7801bc208a53,sg-0cf3cbd4c92f10d5c",
                "Origem_PrefixList": ""
            }
        ],
        "Saida": [
            { "Protocolo": "-1", "Porta": null, "Destino_CIDR": "0.0.0.0/0", "Destino_SG": "" }
        ],
        "Tags": "Owner=Thalys, PreviousProject=proto1, Project=proto2"
    },
    {
        "Nome": "proto2-sg-worker",
        "ID": "sg-0cf3cbd4c92f10d5c",
        "Entrada": [],
        "Saida": [
            { "Protocolo": "-1", "Porta": null, "Destino_CIDR": "0.0.0.0/0", "Destino_SG": "" }
        ],
        "Tags": "Owner=Thalys, Project=proto2"
    },
    {
        "Nome": "proto2-sg-app",
        "ID": "sg-08c0c7801bc208a53",
        "Entrada": [
            {
                "Protocolo": "tcp",
                "Porta": 80,
                "Origem_CIDR": "",
                "Origem_SG": "sg-06c2cf301fb1fdb9b",
                "Origem_PrefixList": ""
            }
        ],
        "Saida": [
            { "Protocolo": "-1", "Porta": null, "Destino_CIDR": "0.0.0.0/0", "Destino_SG": "" }
        ],
        "Tags": "Owner=Thalys, Project=proto2"
    },
    {
        "Nome": "proto2-sg-alb",
        "ID": "sg-06c2cf301fb1fdb9b",
        "Entrada": [
            {
                "Protocolo": "tcp",
                "Porta": 80,
                "Origem_CIDR": "",
                "Origem_SG": "",
                "Origem_PrefixList": "pl-b6a144df"
            }
        ],
        "Saida": [
            { "Protocolo": "tcp", "Porta": 80, "Destino_CIDR": "", "Destino_SG": "sg-08c0c7801bc208a53" }
        ],
        "Tags": "Owner=Thalys, Project=proto2"
    }
]
```

Conferência:

| SG | Esperado | Obtido |
|---|---|---|
| `proto2-sg-alb` | Entrada 80 só da prefix list da CloudFront; saída 80 só para o `proto2-sg-app`, sem `0.0.0.0/0` | ✅ Entrada `pl-b6a144df`; saída `sg-08c0c7801bc208a53` |
| `proto2-sg-app` | Entrada 80 só do `proto2-sg-alb`; sem porta 22 | ✅ Entrada `sg-06c2cf301fb1fdb9b` |
| `proto2-sg-worker` | Nenhuma entrada | ✅ `Entrada` vazia |
| `proto1-sg-db` | 5432 do `proto1-sg-web`, do `proto2-sg-app` e do `proto2-sg-worker`; tags de recurso modificado | ✅ `sg-09b1318a081965dfc` (sprint 1), `sg-08c0c7801bc208a53`, `sg-0cf3cbd4c92f10d5c`; `PreviousProject=proto1`, `Project=proto2` |

Os SGs da sprint 2 recebem `Name` pelo `tag_spec` (omitido na saída acima, que filtra a tag `Name`); o `proto1-sg-db` manteve o nome.

### Verificações que dependem das próximas issues

| Verificação | Depende de | Situação |
|---|---|---|
| Acesso direto ao DNS do ALB pela internet bloqueado (timeout, porque o SG não aceita a origem) | ALB criado (#83) | ✅ 2026-12-07: `curl` do CloudShell para `http://proto2-alb-516917016.us-east-2.elb.amazonaws.com/` sem resposta em 10 s (`HTTP 000`). Detalhes no [report 14](report_14_alb.md), seção 7 |
| Instância do app conecta ao RDS na 5432 | ASG do app (#85) | Pendente |

Os resultados entram nesta seção quando cada recurso existir, como foi feito com o teste de conexão do report 02.

## 8. Como conectar / integrar

- **ALB (report 14, #83):** `create-load-balancer --security-groups <SG_ALB_ID>`. O `14_alb.sh` pode ler o `SG_ALB_ID` do `infra/.state/outputs.env`, ou buscá-lo pelo nome `proto2-sg-alb`.
- **Launch template do app (report 16, #85):** `SecurityGroupIds=[<SG_APP_ID>]`. O health check do target group (porta 80) já passa pela regra ALB → app.
- **Launch template dos workers (report 17, #86):** `SecurityGroupIds=[<SG_WORKER_ID>]`.
- **Cutover (report 18, #87):** remover do `proto1-sg-db` a regra que aceita o `proto1-sg-web`:

  ```bash
  aws ec2 revoke-security-group-ingress --group-id sg-035eab28e4158d2d8 \
    --ip-permissions '[{"IpProtocol":"tcp","FromPort":5432,"ToPort":5432,"UserIdGroupPairs":[{"GroupId":"sg-09b1318a081965dfc"}]}]'
  ```

> Ao criar o ALB ou um launch template pelo console, o assistente sugere o SG *default* da VPC. É preciso trocar pelo SG deste report e remover o *default*.

## 9. Custos

Security groups e prefix lists gerenciadas são **gratuitos**, sem cobrança por regra.

## 10. Problemas encontrados e soluções


| Problema | Solução |
|---|---|
| `git switch dev` → `fatal: invalid reference: dev` no CloudShell. O clone era da sprint 1, de antes de a `dev` existir; o `00_env.sh` antigo fixava `PROJECT=proto1` (o `require_env` mostrou "projeto proto1") e o `lib.sh` antigo não tinha `retag_as_proto2` | Parado antes de criar qualquer recurso (os blocos 0/6 e 1/6 só leem). `git fetch origin` antes do `git switch dev`, e conferir que o ambiente mostra `projeto proto2` |
| Ao repetir a preparação, foi colada no CloudShell a saída anterior (com o prompt `aws-prototype $`) em vez dos comandos: tudo deu `command not found`, e as linhas iniciadas por `>` viraram redirecionamentos e criaram arquivos vazios na pasta do repositório | Nenhum recurso foi criado. Os arquivos vazios foram apagados (`rm -f -- '[' done existing=*`) e a preparação foi refeita copiando só os comandos, um bloco por vez, conferindo cada saída |
| `MaxEntries` da prefix list da CloudFront veio `None` | Listas gerenciadas pela AWS não informam `MaxEntries`. O script passou a mostrar a quantidade de blocos de IP (`get-managed-prefix-list-entries`); o peso 55 da regra vem da documentação da CloudFront |

## 11. Como desfazer

Se o script parar no meio (ex.: sessão do CloudShell expirada), os SGs já criados fazem a próxima execução abortar no bloco 0/6. Para recomeçar, desfaça o que foi criado na ordem abaixo e rode de novo.

Ordem (o report 08 consolida o teardown dos dois protótipos):

1. Tirar os SGs do ALB e dos launch templates, ou apagar esses recursos antes (reports 14, 16 e 17). Um SG em uso não pode ser apagado.
2. Remover do `proto1-sg-db` as regras que apontam para os SGs da sprint 2 (um SG referenciado por outro não pode ser apagado):

   ```bash
   aws ec2 revoke-security-group-ingress --group-id sg-035eab28e4158d2d8 \
     --ip-permissions "[{\"IpProtocol\":\"tcp\",\"FromPort\":5432,\"ToPort\":5432,\"UserIdGroupPairs\":[{\"GroupId\":\"${SG_APP_ID}\"},{\"GroupId\":\"${SG_WORKER_ID}\"}]}]"
   ```

3. Remover a referência cruzada entre o ALB e o app (a saída do `proto2-sg-alb` aponta para o `proto2-sg-app` e a entrada do app aponta para o ALB):

   ```bash
   aws ec2 revoke-security-group-egress --group-id "${SG_ALB_ID}" \
     --ip-permissions "[{\"IpProtocol\":\"tcp\",\"FromPort\":80,\"ToPort\":80,\"UserIdGroupPairs\":[{\"GroupId\":\"${SG_APP_ID}\"}]}]"
   ```

4. Apagar os três SGs:

   ```bash
   aws ec2 delete-security-group --group-id "${SG_APP_ID}"      # proto2-sg-app
   aws ec2 delete-security-group --group-id "${SG_ALB_ID}"      # proto2-sg-alb
   aws ec2 delete-security-group --group-id "${SG_WORKER_ID}"   # proto2-sg-worker
   ```

As variáveis vêm do `infra/.state/outputs.env` (`source infra/.state/outputs.env`). O `proto1-sg-db` continua existindo até o teardown do RDS (#26); suas tags `proto2` ficam, porque o recurso foi de fato modificado nesta sprint.

## 12. Referências

- [Security groups da VPC](https://docs.aws.amazon.com/vpc/latest/userguide/vpc-security-groups.html)
- [Regras de security group](https://docs.aws.amazon.com/vpc/latest/userguide/security-group-rules.html)
- [Prefix lists gerenciadas pela AWS](https://docs.aws.amazon.com/vpc/latest/userguide/working-with-aws-managed-prefix-lists.html)
- [Restringir o acesso a Application Load Balancers pela CloudFront](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/restrict-access-to-load-balancer.html)
- [Security groups do Application Load Balancer](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-update-security-groups.html)
- [AWS Systems Manager Session Manager](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager.html)
