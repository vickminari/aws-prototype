# Report 16 — Launch template e Auto Scaling da aplicação

| Campo | Valor |
|---|---|
| Responsável | Jailson Zarur |
| Issue | #85 |
| Data | 2026-12-08 |
| Projeto (AWS Settings) | `proto-tes` |
| Região | `us-east-2` (Ohio) |
| Como foi criado | Script `infra/scripts/16_asg_app.sh` no CloudShell (seção 4) |
| Script relacionado | `infra/scripts/16_asg_app.sh` (usa `00_env.sh` e `lib.sh`, com `PROJECT=proto2`); `infra/ec2/user-data-app.sh`, `infra/ec2/cloudwatch-agent.json` e `docker-compose.app.yml` |

> **Resultado:** criado em 2026-12-08. A aplicação abre por `https://d650hdzjflpz8.cloudfront.net`, servida pelo ASG, o teste de escala por CPU levou o grupo de 1 a 3 instâncias e de volta a 1, e o de memória, repetido com o comando corrigido, de 1 a 2 e de volta a 1 (seção 7.5). O primeiro teste de memória não escalou porque o comando não ocupava memória suficiente (seção 10).

## 1. Objetivo

Colocar a aplicação (API + frontend) atrás do `proto2-alb` em instâncias que nascem prontas e são criadas e encerradas sozinhas. Na sprint 1 a aplicação rodava numa única EC2 configurada à mão (`proto1-app`, report 06); se ela caísse ou ficasse sobrecarregada, o site caía junto. Este report cria:

- **`proto2-lt-app`** (launch template): a receita da instância, com tipo `t3.small` *unlimited*, `proto2-sg-app`, `proto2-app-role`, IMDSv2 e o user data que sobe os containers `api` e `web`;
- **`proto2-asg-app`** (Auto Scaling group): de **1 a 3** instâncias nas subnets públicas A e B, registradas no `proto2-tg-app`, com o health check do ALB;
- **duas políticas de escala** (*target tracking*): média de CPU em 80% e média de memória em 80%;
- **CloudWatch Agent** em cada instância, que publica o uso de memória (a AWS só mede CPU sozinha);
- **ações agendadas** que zeram o grupo de madrugada e o religam de manhã (ADR-032);
- **log group `/proto2/app`**, para os logs da API, do Nginx e do boot sobreviverem às instâncias, que são descartáveis.

Com isso o endereço da CloudFront (report 15), que respondia 503 por falta de instâncias, passa a abrir a aplicação.

## 2. Pré-requisitos

| Recurso | Report | Como o script encontra |
|---|---|---|
| `proto1-vpc`, `proto1-public-a` e `proto1-public-b` | 01 (#17) | Tag `Name` |
| `proto2-app-role` (instance profile, com `AmazonSSMManagedInstanceCore` e `CloudWatchAgentServerPolicy`) e `/proto2/prod/*` | 12 (#81) | Nome do instance profile; o script confere as duas policies |
| `proto2-sg-app` (entrada 80 só do `proto2-sg-alb`) e a regra 5432 no `proto1-sg-db` | 13 (#82) | Nome do SG dentro da `proto1-vpc` |
| `proto2-alb` e `proto2-tg-app` (health check `/api/health/live`) | 14 (#83) | Nome do target group |
| `proto2-cdn` (`https://d650hdzjflpz8.cloudfront.net`), já em `/proto2/prod/CSRF_TRUSTED_ORIGINS` | 15 (#84) | Comentário da distribuição, só para o teste final |
| Imagens `ghcr.io/vickminari/aws-prototype-api:<sha>` e `-web:<sha>` | #65 | O script consulta o GHCR com o `IMAGE_TAG` |
| Parâmetro `/proto2/prod/IMAGE_TAG` | #87 (atualizado pelo `18_deploy.sh`) | O script para se ele não existir |

**`proto1-app` parada antes da primeira instância.** O RDS é compartilhado, e a primeira instância deste grupo aplica a migração da sprint 2 (`6a2396e933d3`). Se a `proto1-app` reiniciar depois disso, o Alembic dela não reconhece a revisão nova e o container entra em laço (ARQ §9.5, ADR-027). Por isso ela é parada antes de rodar o script; a PoC da CloudFront (`proto2-cdn-poc`) e o endereço `52-15-241-143.sslip.io` saem do ar junto. Foi parada em 2026-12-08, antes do script (`i-0aef26cfc5b4bbb7f`; seção 4). O resto do cutover (liberar o `proto1-eip` e remover a regra do `proto1-sg-web` no `proto1-sg-db`) fica no report 18 (#87), depois de a aplicação nova estar validada.

```bash
PROTO1_ID=$(aws ec2 describe-instances \
  --filters "Name=tag:Name,Values=proto1-app" "Name=instance-state-name,Values=running" \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
aws ec2 stop-instances --instance-ids "$PROTO1_ID"
```

**`IMAGE_TAG`.** O user data faz checkout desse SHA e baixa as imagens com a mesma tag, então o SHA precisa (1) ter as imagens `api` e `web` no GHCR e (2) conter o `docker-compose.app.yml`, que nasce nesta issue. O script confere os dois itens antes de criar qualquer recurso.

- **Depois do merge desta issue na `dev`** (caminho normal): usar o SHA completo do último commit da `dev`, quando o workflow *Images* dele terminar.
- **Antes do merge:** publicar as imagens do último commit da branch pelo disparo manual (`gh workflow run images.yml --ref infra/85-asg-app`) e usar esse SHA.

O parâmetro é o mesmo para o app e para os workers (report 17). Se o `proto2-asg-worker` já existir, o SHA precisa conter também o `docker-compose.worker.yml`, ou seja, ser um commit da `dev` posterior ao merge das duas issues; avisar a equipe antes de trocar o valor.

```bash
# Parâmetro ainda não existe: cria com as tags
aws ssm put-parameter --name /proto2/prod/IMAGE_TAG --type SecureString \
  --value <sha-completo> --tags Key=Project,Value=proto2 Key=Owner,Value=<nome>
# Já existe: só troca o valor (--overwrite não aceita --tags)
aws ssm put-parameter --name /proto2/prod/IMAGE_TAG --value <sha-completo> --overwrite
```

## 3. Decisões e configurações

### Launch template × instância avulsa

Na sprint 1 a instância foi criada uma vez (`06_ec2.sh`) e configurada por dentro: o deploy entrava nela, fazia `git pull` e reconstruía as imagens. Isso não serve para um grupo que cria instâncias sozinho, porque ninguém entra numa instância nova para configurá-la.

| | Instância avulsa (`proto1-app`) | Launch template + ASG (`proto2-asg-app`) |
|---|---|---|
| Quem cria a instância | Uma pessoa, uma vez | O ASG, sempre que precisa |
| Configuração | Feita por dentro, ao longo do tempo | Toda no template e no user data; a instância é descartável |
| Código | Construído na instância (`docker compose up --build`) | Imagens prontas do GHCR (ADR-025) |
| Falha da instância | Site fora do ar até alguém agir | O ASG substitui a instância |
| Endereço | Elastic IP fixo | Nenhum fixo: o ALB encontra as instâncias pelo target group |
| Nova versão | `deploy.sh` na instância | Troca do `IMAGE_TAG` + instance refresh (report 18) |

### Launch template `proto2-lt-app`

| Configuração | Valor | Por quê |
|---|---|---|
| AMI | `resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64` | O template resolve o parâmetro público a cada instância nova: sempre o Amazon Linux 2023 mais recente |
| Tipo | `t3.small` (2 vCPU, 2 GB) | Com 1 GB (`t3.micro`), Docker + Nginx + Uvicorn + agentes já ficariam perto de 80% de memória e disparariam a escala sem demanda (ADR-028). Permitido no plano gratuito (report 09) |
| Créditos de CPU | **`unlimited`** | Um T3 em `standard`, sem créditos, fica preso à linha de base (20% por vCPU): a CPU nunca chegaria a 80% e a escala por CPU ficaria cega. Em `unlimited` a instância sustenta 100% e paga o excedente (seção 9) |
| Monitoramento | detalhado (1 min) | No básico a CPU chega ao CloudWatch a cada 5 min, e a política demoraria mais que os 3 min do RNF-05 para reagir |
| SG | `proto2-sg-app` | Entrada só na porta 80 e só do `proto2-sg-alb` |
| IAM | instance profile `proto2-app-role` | S3 em `users/*`, envio à fila, leitura de `/proto2/prod*`, Session Manager e CloudWatch, sem chaves na máquina (report 12) |
| IMDS | v2 obrigatório, hop limit 2 | A API roda em container: com hop limit 1 a resposta do metadata não chega a ela e o boto3 ficaria sem as credenciais da role (ADR-013) |
| Disco | 20 GB gp3, criptografado, apagado com a instância | Sistema + imagens `api` e `web`; nada persistente fica na instância |
| Key pair | nenhum | Acesso só pelo Session Manager, sem porta 22 (ADR-004) |
| User data | `infra/ec2/user-data-app.sh` | Tabela abaixo |
| Tags | instância `proto2-app`, volume `proto2-app-root`, `Project=proto2`, `Owner` | As instâncias são criadas pelo ASG; as tags vêm do template |

### User data (`infra/ec2/user-data-app.sh`)

Roda uma vez, como root, no primeiro boot de cada instância.

| Passo | O que faz | Por quê |
|---|---|---|
| 1 | Lê o ID da instância e a região no metadata (IMDSv2) | A região vai para o AWS CLI; o ID dá nome aos log streams |
| 2 | `dnf install docker git` e o plugin Compose | Nada é construído na instância, então não há Buildx nem swap |
| 3 | Lê `/proto2/prod/IMAGE_TAG`, clona o repositório público em `/opt/proto2` e faz checkout desse SHA | O compose, o `load-env.sh` e a configuração do agente são os da mesma versão das imagens |
| 4 | Instala e inicia o CloudWatch Agent com `infra/ec2/cloudwatch-agent.json` | Memória para a política de escala e o log do boot no CloudWatch. Se falhar, só avisa: o site sobe sem a métrica de memória |
| 5 | `load-env.sh` com `PARAM_PATH=/proto2/prod/` → `.env` (permissão 600) | Configuração e segredos vêm da Parameter Store com a role da instância |
| 6 | `docker compose -f docker-compose.app.yml pull` e `up -d --wait` | `--wait` só retorna com `api` e `web` saudáveis; em falha, os logs dos containers vão para o log do boot |

O log fica em `/var/log/proto2-user-data.log` e, pelo agente, em `/proto2/app` no stream `user-data/<id da instância>`. Assim ele continua disponível depois que o ASG substitui uma instância que não ficou saudável.

### `docker-compose.app.yml`

| Configuração | Valor | Por quê |
|---|---|---|
| Imagens | `ghcr.io/vickminari/aws-prototype-api:${IMAGE_TAG}` e `-web:${IMAGE_TAG}` | Sem `build` (ADR-025); sem `IMAGE_TAG` o compose falha com mensagem clara |
| `ENVIRONMENT` | `prod`, fixo no compose | O `.env` não consegue desligar as validações de produção |
| `RUN_MIGRATIONS` | `1` | A API aplica as migrações ao iniciar; com várias instâncias subindo juntas, o advisory lock do Alembic deixa uma migrar por vez (ADR-027) |
| Health check dos containers | `GET /api/health/live` (na `api` direto; no `web` passando pelo Nginx) | O mesmo caminho do ALB, sem consultar o banco: uma oscilação do RDS não marca o container como doente |
| Portas | só `80:80` no `web` | O HTTPS termina na CloudFront; sem certificado, o Nginx da imagem sobe no modo HTTP, que é o que o health check do ALB exige (report 14). Não há `certbot` |
| `restart` | `unless-stopped` | Os containers voltam sozinhos se caírem ou se a instância reiniciar |
| Logs | driver `awslogs`, grupo `/proto2/app`, streams `api/<instância>` e `web/<instância>` | Os logs continuam no CloudWatch depois que a instância é encerrada |

### CloudWatch Agent (`infra/ec2/cloudwatch-agent.json`)

| Configuração | Valor | Por quê |
|---|---|---|
| Métrica | `mem_used_percent`, a cada 60 s, namespace `CWAgent` | A AWS não enxerga a memória de dentro da instância; sem o agente só existiria a política de CPU |
| Dimensões | `AutoScalingGroupName` e `InstanceId`, com agregação por `AutoScalingGroupName` | A agregação publica uma métrica só com o nome do grupo, que é a que a política lê; a média dela é a do grupo. A dimensão `InstanceId` mostra qual instância está cheia |
| Log | `/var/log/proto2-user-data.log` → `/proto2/app`, stream `user-data/<instância>` | Diagnóstico de uma instância que não subiu |

### Auto Scaling group `proto2-asg-app`

| Configuração | Valor | Por quê |
|---|---|---|
| Capacidade | mínima **1**, desejada 1, máxima **3** | Uma instância atendendo; 3 limita o custo e as conexões ao RDS (ADR-027) |
| Subnets | `proto1-public-a` e `proto1-public-b` | Duas AZs. Públicas porque a VPC não tem NAT, e a instância precisa sair até o GHCR, o SSM e o S3 (ADR-026); a entrada continua restrita ao ALB pelo SG |
| Target group | `proto2-tg-app` | O ASG registra e remove as instâncias sozinho |
| Health check | **ELB**, grace de 300 s | Vale o `/api/health/live` do ALB, não só "a máquina está ligada". O grace cobre o boot, o pull das imagens e as migrações |
| Warm-up padrão | 300 s | As métricas de uma instância nova só entram na média depois de ela estar atendendo |
| Versão do template | `$Latest` | Uma versão nova do template vale para as próximas instâncias |
| Métricas do grupo | habilitadas, 1 min | `GroupDesiredCapacity` e `GroupInServiceInstances`, sem custo: são o gráfico do teste de escala |

### As duas políticas de escala

| Política | Métrica | Alvo |
|---|---|---|
| `proto2-app-cpu-80` | `ASGAverageCPUUtilization` (pronta, média do grupo) | 80% |
| `proto2-app-mem-80` | `CWAgent / mem_used_percent`, dimensão `AutoScalingGroupName`, estatística `Average` | 80% |

No *target tracking* o Auto Scaling cria os alarmes sozinho e calcula quantas instâncias manter para a média ficar perto do alvo: com 1 instância a 100% de CPU, pede 2 (100 ÷ 80, arredondado para cima). Para cada política ele cria dois alarmes:

- **alto:** a métrica acima de 80% por 3 minutos seguidos → cria instâncias (RNF-05);
- **baixo:** a métrica abaixo de 72% (90% do alvo) por 15 minutos → remove uma. O scale-in é lento de propósito, para o grupo não ficar oscilando. O próprio Auto Scaling recalcula esse limiar conforme a capacidade: durante o teste, com mais instâncias, o de CPU estava em 56% (seção 7.5).

Com as duas políticas ativas, o grupo cresce se **qualquer uma** pedir e só encolhe quando **as duas** permitem. Foram mantidas separadas, e não uma métrica combinada, porque a ERS pede o gatilho em "CPU ou RAM acima de 80%".

### Ações agendadas (ADR-032)

| Ação | Quando (Brasília) | Efeito |
|---|---|---|
| `proto2-app-noite` | todo dia às 02:00 | mínimo 0, desejada 0 |
| `proto2-app-manha` | todo dia às 07:00 | mínimo 1, desejada 1 |

O mínimo acompanha a desejada, senão o grupo voltaria a 1 sozinho. Com o grupo em 0 a CloudFront responde 503 (o ALB sem alvos). O padrão do script é desligar às 00:00; nesta execução foi usado `STOP_HOUR=2`, para os testes da véspera da apresentação não serem interrompidos. As horas mudam com `STOP_HOUR` e `START_HOUR`; `NIGHTLY_SCHEDULE=0` não cria as ações. Para escalar à mão, ver a seção 8.

### Convenções

Recursos novos com prefixo `proto2-` e tags `Project=proto2` e `Owner` (ADR-019): launch template, ASG (tags sem propagação; as instâncias recebem as do template) e log group. Políticas de escala, alarmes do target tracking e ações agendadas não aceitam tags pelo script; o nome identifica o projeto.

## 4. Passo a passo

Executado em 2026-12-08, das 20:00 às 21:52 (Brasília; 23:00 às 00:52 UTC), no CloudShell.

**Preparação:** o repositório na `dev`, o responsável e o `IMAGE_TAG` com o commit do merge das issues #85 e #86 (seção 2). O parâmetro já existia, criado para os workers (report 17), e passou à versão 2.

```bash
cd ~/aws-prototype && git fetch origin && git switch dev && git pull --ff-only
git log -1 --format=%H
export OWNER=Jailson AWS_PAGER=""
aws ssm put-parameter --name /proto2/prod/IMAGE_TAG --overwrite \
  --value d7145386f3b2a20dc390c7de3e1aea1ff70e5487
aws ssm get-parameter --name /proto2/prod/IMAGE_TAG --with-decryption --query Parameter.Value --output text
```

```text
d7145386f3b2a20dc390c7de3e1aea1ff70e5487
{
    "Version": 2,
    "Tier": "Standard"
}
d7145386f3b2a20dc390c7de3e1aea1ff70e5487
```

**`proto1-app` parada** (comandos da seção 2):

```text
i-0aef26cfc5b4bbb7f
"CurrentState": {"Code": 64, "Name": "stopping"}, "PreviousState": {"Code": 16, "Name": "running"}
parada
```

**Execução** (com `bash`, num processo separado: o `fail()` do `lib.sh` não encerra a sessão do CloudShell). O script espera até 10 min pela primeira instância saudável; `STOP_HOUR=2` adia a ação da noite (seção 3):

```bash
STOP_HOUR=2 bash infra/scripts/16_asg_app.sh
```

```text
==> 0/7 Localizando rede, SG, role, target group e IMAGE_TAG
    VPC_ID=vpc-0e3944afb658f063f
    SUBNET_PUBLIC_A_ID=subnet-020460f423e4aa900
    SUBNET_PUBLIC_B_ID=subnet-030019050f42c15e0
    SG_APP_ID=sg-08c0c7801bc208a53
    TG_APP_ARN=arn:aws:elasticloadbalancing:us-east-2:490711050705:targetgroup/proto2-tg-app/4501e6a66fc351c1
Região: us-east-2 · IMAGE_TAG: d7145386f3b2a20dc390c7de3e1aea1ff70e5487 · Owner: Jailson

==> 1/7 Log group /proto2/app (retenção de 7 dias)

==> 2/7 Launch template proto2-lt-app (t3.small, CPU unlimited)
    LT_APP_ID=lt-0c7fe1b73c6f2c303

==> 3/7 Auto Scaling group proto2-asg-app (mínimo 1, máximo 3)

==> 4/7 Políticas proto2-app-cpu-80 e proto2-app-mem-80 (alvo 80%)

==> 5/7 Ações agendadas (America/Sao_Paulo)
    proto2-app-noite: 0 instâncias às 02:00 · proto2-app-manha: 1 instância às 07:00

==> 6/7 Esperando a primeira instância ficar saudável no proto2-tg-app (até 10 min)
    23:06:54  nenhuma instância registrada ainda
    23:07:10  initial
    23:07:25  initial
    23:07:41  unhealthy
    23:07:57  unhealthy
    23:08:13  unhealthy
    23:08:29  unhealthy
    23:08:45  unhealthy
    23:09:01  unhealthy
    Instância saudável no proto2-tg-app
```

O grupo foi criado às 23:06:48 UTC e a primeira instância ficou saudável no target group entre 23:09:01 e 23:09:17: cerca de **2 min 30 s** do lançamento ao tráfego, com o boot, o pull das imagens e a migração da sprint 2 no RDS. O `unhealthy` do meio é o health check do ALB respondendo antes de os containers subirem.

## 5. Equivalente via AWS CLI

```bash
export OWNER=<SeuNome>
bash infra/scripts/16_asg_app.sh
# opcional: NIGHTLY_SCHEDULE=0 (sem ações agendadas) ou STOP_HOUR=1 START_HOUR=8
```

| Bloco | O que faz |
|---|---|
| `00_env.sh` / `lib.sh` | `export PROJECT=proto2` antes do `source`; `require_env` confere o CloudShell e o `OWNER` |
| 0/7 | Localiza a VPC, as subnets públicas, o `proto2-sg-app`, o instance profile (e as duas policies gerenciadas), o `proto2-tg-app` e o `IMAGE_TAG`; confere no GHCR as imagens `api` e `web` com essa tag e, no GitHub, o `docker-compose.app.yml` nesse commit; aborta se o launch template ou o ASG já existirem |
| 1/7 | `create-log-group /proto2/app` (se não existir) e `put-retention-policy` de 7 dias |
| 2/7 | `create-launch-template` com o JSON da seção 3 e o user data em base64 |
| 3/7 | `create-auto-scaling-group` (1/1/3, public-a/b, `proto2-tg-app`, health check ELB) e `enable-metrics-collection` |
| 4/7 | `put-scaling-policy` das duas políticas de target tracking (CPU e memória em 80%) |
| 5/7 | `put-scheduled-update-group-action`: 0 instâncias à noite e 1 de manhã, com `--time-zone America/Sao_Paulo` |
| 6/7 | `describe-target-health` a cada 15 s, até uma instância ficar `healthy` (falha depois de 10 min) |
| 7/7 | Tabelas do ASG, das instâncias, dos alvos, das políticas e das ações agendadas; `curl` em `https://<dist>.cloudfront.net/api/health` |

Os IDs vão para `infra/.state/outputs.env` (`LT_APP_ID`, `TG_APP_ARN`, `SG_APP_ID` e os de rede).

## 6. Recursos criados

| Recurso | Nome | ID / ARN | Tags |
|---|---|---|---|
| Launch template | `proto2-lt-app` | `lt-0c7fe1b73c6f2c303` | `Project=proto2`, `Owner=Jailson` |
| Auto Scaling group | `proto2-asg-app` | — | `Project=proto2`, `Owner=Jailson` |
| Política de escala | `proto2-app-cpu-80` | ARN no `describe-policies` | — |
| Política de escala | `proto2-app-mem-80` | ARN no `describe-policies` | — |
| Alarmes do target tracking (CPU) | `TargetTracking-proto2-asg-app-AlarmHigh-fbcdce41-2b0e-46be-80c6-af9faf65f1ff` e `-AlarmLow-4437f316-bdb3-4384-afdc-215425fb428f` | criados e apagados pelo Auto Scaling | — |
| Alarmes do target tracking (memória) | `TargetTracking-proto2-asg-app-AlarmHigh-dfb67310-811a-42a4-9d95-f278a7758a0a` e `-AlarmLow-70e3c5ab-d440-4280-8395-155f152fb247` | criados e apagados pelo Auto Scaling | — |
| Ações agendadas | `proto2-app-noite` (02:00) e `proto2-app-manha` (07:00) | — | — |
| Log group | `/proto2/app` (7 dias) | — | `Project=proto2`, `Owner=Jailson` |

Usados sem alteração: `proto2-sg-app` (`sg-08c0c7801bc208a53`), `proto2-tg-app` e a `proto2-app-role`. Modificado: o parâmetro `/proto2/prod/IMAGE_TAG` (versão 2, com o SHA `d7145386f3b2a20dc390c7de3e1aea1ff70e5487`).

As instâncias (`proto2-app`) e os volumes (`proto2-app-root`) são criados e apagados pelo ASG; depois do teste de escala ficou a `i-0ae58b76f0c4ab58c`. A `proto1-app` (`i-0aef26cfc5b4bbb7f`) foi parada antes da execução (seção 2).

## 7. Verificação

### 7.1 Antes da AWS (feito no desenvolvimento)

| O que | Como | Resultado |
|---|---|---|
| Script `16_asg_app.sh` | `backend/tests/integration/test_asg_app_script.py`: o script roda com `aws`, `curl` e `sleep` falsos e os testes conferem o JSON do launch template, os argumentos do ASG, as duas políticas, as ações agendadas e as paradas (sem `IMAGE_TAG`, imagem não publicada, commit sem o compose, role sem policy, execução dupla, nenhuma instância saudável) | ✅ 20 testes |
| Checagem das imagens no GHCR | A função `ghcr_has_tag` do script contra o GHCR de verdade | ✅ encontra `api` e `web` de um SHA da `dev`; recusa um SHA inexistente |
| `docker-compose.app.yml` | Subido localmente com imagens construídas do repositório, um PostgreSQL descartável e os logs trocados para locais (sem credencial da AWS) | ✅ `api` e `web` saudáveis em ~25 s; as duas migrações aplicadas; `ENVIRONMENT=prod`; Nginx no modo HTTP; `/api/health/live` → 200 e `/api/health` → `{"status":"ok","db":"ok"}` pelo Nginx |
| Pacotes do user data | `dnf install docker git amazon-cloudwatch-agent stress-ng` num container `amazonlinux:2023` | ✅ os quatro pacotes existem no repositório do AL2023 |
| `cloudwatch-agent.json` | `config-translator` e `-schematest` do próprio agente (1.300073.2), no mesmo container, com a região informada por fora (não há metadata fora da EC2) | ✅ `Valid Json input schema` e `The given config ... is valid`; duas cópias com erro proposital (chave errada e tipo errado) foram recusadas, o que mostra que a validação lê o arquivo |

Não foi possível testar fora da AWS: o user data inteiro (IMDS, role, Parameter Store), o driver `awslogs`, as políticas de escala e o health check do ALB. É o que as seções abaixo verificam.

### 7.2 Configuração e instância saudável

Bloco 7/7 do script:

```text
==> 7/7 Verificação
+----------+--------+--------------+-----------------+------+-------+------------------+
| Desejada | Grace  | HealthCheck  | LaunchTemplate  | Max  |  Min  |      Nome        |
+----------+--------+--------------+-----------------+------+-------+------------------+
|  1       |  300   |  ELB         |  proto2-lt-app  |  3   |  1    |  proto2-asg-app  |
+----------+--------+--------------+-----------------+------+-------+------------------+
+------------+------------+-----------------------+-----------+
|     AZ     |  Estado    |       Instancia       |   Saude   |
+------------+------------+-----------------------+-----------+
|  us-east-2a|  InService |  i-0c81c9fa935faa3c9  |  Healthy  |
+------------+------------+-----------------------+-----------+
+----------------------+-----------+--------+
|         Alvo         |  Estado   | Porta  |
+----------------------+-----------+--------+
|  i-0c81c9fa935faa3c9 |  healthy  |  80    |
+----------------------+-----------+--------+
+---------+-------+---------------------+-------------------------+
| Alarmes | Alvo  |      Politica       |          Tipo           |
+---------+-------+---------------------+-------------------------+
|  2      |  80.0 |  proto2-app-cpu-80  |  TargetTrackingScaling  |
|  2      |  80.0 |  proto2-app-mem-80  |  TargetTrackingScaling  |
+---------+-------+---------------------+-------------------------+
+-------------------+-----------+---------------------+------+--------------+
|       Acao        | Desejada  |        Fuso         | Min  | Recorrencia  |
+-------------------+-----------+---------------------+------+--------------+
|  proto2-app-noite |  0        |  America/Sao_Paulo  |  0   |  0 2 * * *   |
|  proto2-app-manha |  1        |  America/Sao_Paulo  |  1   |  0 7 * * *   |
+-------------------+-----------+---------------------+------+--------------+
https://d650hdzjflpz8.cloudfront.net/api/health → HTTP 200 {"status":"ok","db":"ok"}

==> Pronto. proto2-asg-app com 1 instância atrás do proto2-tg-app
```

![proto2-tg-app: 1 alvo, a instância proto2-app i-0c81c9fa935faa3c9 na porta 80, Healthy](img/report_16_asg_app_01_target_group.png)

**Aceite:** a aplicação abre por `https://d650hdzjflpz8.cloudfront.net`, servida pelo ASG. Cadastro, login, uma escrita (edição do perfil, que exige o CSRF) e logout pelo navegador.

Feito pelo navegador em 2026-12-08, pelo endereço da CloudFront: cadastro de uma conta nova, login, edição do perfil, envio de uma imagem e logout funcionaram. É também o login completo pela `proto2-cdn` que ficou pendente do report 15 (#84): o cookie de sessão e o CSRF funcionam no domínio novo, com a API atrás do ALB.

![Aplicação aberta em d650hdzjflpz8.cloudfront.net/dashboard logo depois do cadastro: Meu Drive vazio e "Conta criada com sucesso!"](img/report_16_asg_app_02_aplicacao.png)

### 7.3 Session Manager sem porta 22

```bash
# A instância aparece como gerenciada pelo SSM
aws ssm describe-instance-information --filters "Key=tag:Name,Values=proto2-app" \
  --query 'InstanceInformationList[].[InstanceId,PingStatus,PlatformName]' --output text
# O SG do app só tem a porta 80, vinda do SG do ALB
aws ec2 describe-security-groups --filters "Name=group-name,Values=proto2-sg-app" \
  --query 'SecurityGroups[0].IpPermissions[].[FromPort,ToPort,UserIdGroupPairs[0].GroupId]' --output text
```

Na instância (console → EC2 → Connect → Session Manager):

```bash
sudo tail -n 20 /var/log/proto2-user-data.log
sudo docker compose -f /opt/proto2/docker-compose.app.yml ps
sudo systemctl is-active amazon-cloudwatch-agent
```

```text
i-0c81c9fa935faa3c9     Online  Amazon Linux
80      80      sg-06c2cf301fb1fdb9b
```

A instância está `Online` no SSM, e o `proto2-sg-app` tem uma única regra de entrada: porta 80 a partir do `proto2-sg-alb` (`sg-06c2cf301fb1fdb9b`). Não há porta 22 nem key pair.

Na sessão do Session Manager: o fim do log do user data (Docker 25.0.14, Compose v5.8.1, `api` e `web` saudáveis com as imagens do SHA `d7145386...`, `/api/health/live` → `{"status":"ok"}` e `user-data.done`), os dois containers `healthy` 5 min depois e o CloudWatch Agent `active`.

![Session Manager na i-0c81c9fa935faa3c9: fim do log do user data, docker compose ps com api e web healthy e o agente active](img/report_16_asg_app_03_session_manager.png)

### 7.4 Métrica de memória no CloudWatch

A métrica aparece 1–2 min depois de a instância subir.

```bash
aws cloudwatch get-metric-statistics --namespace CWAgent --metric-name mem_used_percent \
  --dimensions Name=AutoScalingGroupName,Value=proto2-asg-app \
  --start-time "$(date -u -d '-15 min' +%FT%TZ)" --end-time "$(date -u +%FT%TZ)" \
  --period 60 --statistics Average \
  --query 'sort_by(Datapoints,&Timestamp)[-5:].[Timestamp,Average]' --output text
aws cloudwatch describe-alarms --alarm-name-prefix TargetTracking-proto2-asg-app \
  --query 'MetricAlarms[].[AlarmName,MetricName,Threshold,StateValue]' --output table
```

Esperado: valores entre 20% e 50% com o app parado e quatro alarmes (alto e baixo de cada política). Os alarmes baixos começam em `INSUFFICIENT_DATA`, porque precisam de 15 minutos de dados; com o grupo no mínimo, não há o que remover de qualquer forma.

```text
2026-12-08T23:09:00+00:00       24.54536156285159
2026-12-08T23:10:00+00:00       24.40237291602741
2026-12-08T23:11:00+00:00       24.38928096553135
2026-12-08T23:12:00+00:00       24.805768640687326
2026-12-08T23:13:00+00:00       24.58341004398077
+-------------------------------------------------------------------------------+-------------------+-------+---------------------+
|  TargetTracking-proto2-asg-app-AlarmHigh-dfb67310-811a-42a4-9d95-f278a7758a0a |  mem_used_percent |  80.0 |  OK                 |
|  TargetTracking-proto2-asg-app-AlarmHigh-fbcdce41-2b0e-46be-80c6-af9faf65f1ff |  CPUUtilization   |  80.0 |  OK                 |
|  TargetTracking-proto2-asg-app-AlarmLow-4437f316-bdb3-4384-afdc-215425fb428f  |  CPUUtilization   |  72.0 |  INSUFFICIENT_DATA  |
|  TargetTracking-proto2-asg-app-AlarmLow-70e3c5ab-d440-4280-8395-155f152fb247  |  mem_used_percent |  72.0 |  INSUFFICIENT_DATA  |
+-------------------------------------------------------------------------------+-------------------+-------+---------------------+
```

A métrica chegou ao CloudWatch no mesmo minuto em que a instância ficou saudável (23:09). Com a aplicação parada, a instância usa cerca de **24,5%** dos 2 GB, longe dos 80% (ADR-028). O alarme alto de memória saiu de `INSUFFICIENT_DATA` para `OK`: ele lê a métrica do agente pela dimensão `AutoScalingGroupName`.

### 7.5 Teste de escala com `stress-ng`

**CPU.** O Run Command dispara o `stress-ng` em todas as instâncias do grupo, sem abrir sessão:

```bash
date -u +%T   # horário do início
aws ssm send-command --document-name AWS-RunShellScript \
  --targets "Key=tag:aws:autoscaling:groupName,Values=proto2-asg-app" \
  --parameters 'commands=["dnf install -y stress-ng","stress-ng --cpu 2 --timeout 600s"]' \
  --query Command.CommandId --output text

# Acompanhar (repetir a cada minuto):
aws cloudwatch describe-alarms --alarm-name-prefix TargetTracking-proto2-asg-app \
  --query 'MetricAlarms[].[AlarmName,StateValue]' --output text
aws autoscaling describe-scaling-activities --auto-scaling-group-name proto2-asg-app \
  --max-items 3 --query 'Activities[].[StartTime,StatusCode,Description]' --output text
```

Esperado: alarme alto de CPU em ALARM depois de 3 min acima de 80% → atividade *Launching a new EC2 instance* → instância nova atendendo (RNF-05). Cerca de 15 min depois do fim do `stress-ng`, o alarme baixo remove as instâncias extras e o grupo volta a 1.

Resultado em 2026-12-08 (horários em UTC, das atividades do ASG):

| Horário | O que aconteceu |
|---|---|
| 23:19:42 | Alarme alto de CPU em ALARM (`CPUUtilization > 80 for 3 datapoints within 3 minutes`) → a política `proto2-app-cpu-80` muda a desejada de 1 para 2 |
| 23:19:53 | Lançada a `i-0ae58b76f0c4ab58c`, 11 s depois do alarme; atividade concluída às 23:24:59, depois do warm-up de 300 s |
| 23:25:42 | Alarme alto ainda em ALARM → desejada de 2 para 3; lançada a `i-0be2964b333933467` (concluída às 23:31:02) |
| 23:41:18 | Alarme baixo de CPU em ALARM → desejada de 3 para 2; encerrada a `i-0c81c9fa935faa3c9` (a original, onde o `stress-ng` rodou) |
| 23:42:18 | Alarme baixo ainda em ALARM → desejada de 2 para 1; encerrada a `i-0be2964b333933467` |

O gatilho do **RNF-05** funcionou: o alarme é de 3 minutos acima de 80% e a instância nova foi lançada 11 s depois dele. O tempo exato até a instância nova ficar InService não foi medido neste teste (o da atividade, 5 min 5 s, inclui o warm-up de 300 s); a primeira instância do grupo levou 2 min 30 s do lançamento até ficar saudável no target group (seção 4). O horário de início do `stress-ng` também não foi anotado.

O grupo foi a **3** instâncias, e não a 2: seis minutos depois do primeiro lançamento a média do grupo ainda estava acima de 80% e a política pediu mais uma (seção 10). O scale-in começou cerca de 15 min depois do fim do `stress-ng`, uma instância por minuto, e o grupo voltou a 1.

![Alarmes do target tracking durante o teste: o alarme alto de CPU "In alarm" desde 23:19:42; o baixo de CPU com o limiar em 56](img/report_16_asg_app_04_alarme_cpu.png)

![Atividades do proto2-asg-app: lançamento da i-0ae58b76f0c4ab58c pela política proto2-app-cpu-80, em "Waiting for instance warmup"](img/report_16_asg_app_05_atividade_scale_out.png)

![Atividades do proto2-asg-app no fim do teste: três lançamentos (criação do grupo e dois pela política de CPU) e dois encerramentos pelo alarme baixo](img/report_16_asg_app_06_atividades.png)

**Memória.** Com o grupo de volta a 1 instância:

```bash
aws ssm send-command --document-name AWS-RunShellScript \
  --targets "Key=tag:aws:autoscaling:groupName,Values=proto2-asg-app" \
  --parameters 'commands=["dnf install -y stress-ng","stress-ng --vm 1 --vm-bytes 1150M --vm-keep --vm-hang 0 --timeout 600s"]' \
  --query Command.CommandId --output text
```

Os 1150 MB somam-se ao uso de base da instância (24,5% de ~1,9 GB, seção 7.4) e levam o total a cerca de 85%, acima do alvo e longe de 100%, onde o sistema começaria a matar processos. O tamanho é fixo, e não uma porcentagem, pelo motivo abaixo. `--vm-keep --vm-hang 0` mantém a memória ocupada sem variar.

**Primeira tentativa: não escalou.** A primeira tentativa (2026-12-08, 23:51 UTC) usou `--vm-bytes 60%`. O comando terminou com sucesso depois dos 10 min, mas a memória do grupo só foi de 24,3% para 31,2% e nenhuma atividade de escala aconteceu:

```text
2026-12-08T23:43:00+00:00       24.32238928096553
2026-12-08T23:48:00+00:00       30.86529610309911
2026-12-08T23:53:00+00:00       31.221847192390303
2026-12-08T23:58:00+00:00       31.17193413112407
```

A causa foi o comando, não a política. No `stress-ng` 0.15.05, a porcentagem do `--vm-bytes` é calculada sobre a memória **livre** (`MemFree`), não sobre a total. Numa instância com as imagens Docker em cache quase não sobra memória livre (o cache é liberado sob demanda, mas não conta como livre), então 60% disso foi cerca de 125 MB. Conferido num container `amazonlinux:2023` com a mesma versão: com 1380 MB livres, `60%` ocupou 829 MB; com `1150M`, ocupou 1151 MB e os manteve.

**Segunda tentativa: escalou.** Repetido em 2026-12-09 com o comando acima, com o grupo em 1 instância (`i-0ae58b76f0c4ab58c`). Horários em UTC, do Run Command, do histórico do alarme e das atividades do ASG:

| Horário | O que aconteceu |
|---|---|
| 00:23:59 | Run Command `6a4c21fe-4f57-4a53-b57c-e3dec805c36c` enviado (`dnf install` + `stress-ng --vm-bytes 1150M`) |
| 00:24 | `mem_used_percent` do grupo de 23,8% para **81,1%** e lá fica |
| 00:28:09 | Alarme alto de memória em ALARM (3 pontos acima de 80%) → a política `proto2-app-mem-80` muda a desejada de 1 para 2 |
| 00:28:13 | Lançada a `i-0474ba30b6c6b6aaf`, 4 s depois do alarme; atividade concluída às 00:33:20, depois do warm-up de 300 s |
| 00:29 | A instância nova começa a publicar a métrica: a média do grupo cai para ~53% (máximo ainda em ~81%, na instância com o `stress-ng`) |
| 00:32:09 | Alarme alto de memória volta a OK |
| 00:34 | Fim do `stress-ng` (timeout de 600 s): média de volta a ~23% |
| 00:45:27 | Alarme baixo de memória em ALARM (15 min abaixo do limiar), com o de CPU também em ALARM |
| 00:50:27 | Alarme baixo de memória ainda em ALARM → a política `proto2-app-mem-80` muda a desejada de 2 para 1; encerrada a `i-0474ba30b6c6b6aaf` (a instância nova), depois do *connection draining* do ALB |

Memória média e máxima do grupo, por minuto:

```text
00:23  23,8   23,8
00:24  81,1   81,1
00:28  81,9   81,9
00:29  52,4   81,4
00:33  53,1   81,6
00:34  22,7   24,5
```

Do envio do comando ao lançamento da instância nova: **4 min 14 s**, dos quais ~1 min é a instalação do `stress-ng` e a primeira coleta do agente; da memória acima de 80% ao lançamento, os 3 min da avaliação do alarme mais 4 s. Ao contrário do teste de CPU, o grupo parou em 2: com a instância nova a média caiu para ~53%, abaixo do alvo, porque o `stress-ng` só ocupa a memória da instância em que roda.

![Alarmes do target tracking: o alto de memória "In alarm" desde 00:28:09 (mem_used_percent > 80 por 3 minutos); o baixo de memória com o limiar em 56](img/report_16_asg_app_07_alarme_memoria.png)

![Atividades do proto2-asg-app: lançamento da i-0474ba30b6c6b6aaf pelo alarme alto de memória e encerramento pelo alarme baixo, ambos pela política proto2-app-mem-80](img/report_16_asg_app_08_atividades_memoria.png)

### 7.6 Logs

```bash
aws logs describe-log-streams --log-group-name /proto2/app \
  --query 'logStreams[].logStreamName' --output text
aws logs tail /proto2/app --since 10m --log-stream-name-prefix api/
```

Esperado: streams `api/<instância>`, `web/<instância>` e `user-data/<instância>`.

```text
api/i-0ae58b76f0c4ab58c api/i-0be2964b333933467 api/i-0c81c9fa935faa3c9
user-data/i-0ae58b76f0c4ab58c   user-data/i-0be2964b333933467   user-data/i-0c81c9fa935faa3c9
web/i-0ae58b76f0c4ab58c web/i-0be2964b333933467 web/i-0c81c9fa935faa3c9
```

As três instâncias que existiram no teste têm os três streams, inclusive as duas já encerradas: os logs sobreviveram às instâncias. A saída do `aws logs tail` não foi guardada.

## 8. Como conectar / integrar

- **Deploy (report 18, #87):** o `18_deploy.sh` grava o SHA novo em `/proto2/prod/IMAGE_TAG` e dispara um instance refresh neste grupo. Cada instância nova lê o parâmetro no boot, então instâncias criadas por scale-out também sobem na versão em produção.
- **Workers (report 17, #86):** usam o mesmo `IMAGE_TAG`. A verificação ponta a ponta do report 17 (enviar um vídeo pela interface) depende deste grupo no ar.
- **Teste de carga (#88):** o alvo é `https://d650hdzjflpz8.cloudfront.net`. Se a carga não levar a CPU a 80%, o `stress-ng` da seção 7.5 comprova o gatilho.
- **Escalar à mão para economizar** (ADR-032):

  ```bash
  # Desligar agora (o site responde 503 até religar)
  aws autoscaling update-auto-scaling-group --auto-scaling-group-name proto2-asg-app \
    --min-size 0 --desired-capacity 0
  # Religar (cerca de 3 min até a instância ficar saudável)
  aws autoscaling update-auto-scaling-group --auto-scaling-group-name proto2-asg-app \
    --min-size 1 --desired-capacity 1

  # Dia sem uso: desligar e apagar a ação da manhã, para o grupo não religar sozinho
  aws autoscaling delete-scheduled-action --auto-scaling-group-name proto2-asg-app \
    --scheduled-action-name proto2-app-manha
  # Trabalho de madrugada (ex.: véspera da apresentação): apagar a ação da noite
  aws autoscaling delete-scheduled-action --auto-scaling-group-name proto2-asg-app \
    --scheduled-action-name proto2-app-noite

  # Recriar as ações (os mesmos comandos do bloco 5/7 do script)
  aws autoscaling put-scheduled-update-group-action --auto-scaling-group-name proto2-asg-app \
    --scheduled-action-name proto2-app-noite --recurrence "0 2 * * *" \
    --time-zone America/Sao_Paulo --min-size 0 --desired-capacity 0
  aws autoscaling put-scheduled-update-group-action --auto-scaling-group-name proto2-asg-app \
    --scheduled-action-name proto2-app-manha --recurrence "0 7 * * *" \
    --time-zone America/Sao_Paulo --min-size 1 --desired-capacity 1
  ```

- **Logs:** CloudWatch Logs → `/proto2/app`, retenção de 7 dias. `aws logs tail /proto2/app --follow` acompanha todas as instâncias de uma vez.
- **Acesso à instância:** Session Manager (console → EC2 → Connect), sem chave e sem porta 22.

## 9. Custos

| Item | Preço de referência (`us-east-2`) | Uso previsto |
|---|---|---|
| `t3.small` | US$ 0,0208/h por instância | 1 instância, 19 h por dia com a escala agendada: ~US$ 0,40/dia |
| Excedente de CPU (*unlimited*) | US$ 0,05 por vCPU-hora acima da linha de base | Só no teste de carga e no `stress-ng`: centavos |
| IPv4 público por instância | US$ 0,005/h | junto com as horas da instância |
| EBS gp3 20 GB | US$ 0,08 por GB-mês | só enquanto a instância existe: ~US$ 0,05/dia |
| Monitoramento detalhado | US$ 2,10 por instância-mês | proporcional às horas ligadas: ~US$ 0,05/dia |
| Métricas do CloudWatch Agent | US$ 0,30 por métrica-mês (10 gratuitas) | 1 do grupo + 1 por instância: dentro da cota gratuita |
| Alarmes do target tracking | US$ 0,10 por alarme-mês (10 gratuitos) | 4 alarmes; somados aos dos workers, perto da cota gratuita |
| CloudWatch Logs | US$ 0,50/GB ingerido | poucos MB |
| Launch template, ASG, políticas e ações agendadas | gratuitos | — |

O total cabe na estimativa da ARQ §13 (~US$ 5–10 para o app com escala agendada). Com 3 instâncias ligadas 24 h o custo triplicaria, por isso o máximo de 3 e as ações agendadas.

## 10. Problemas encontrados e soluções

| Problema | Solução |
|---|---|
| No teste de CPU o grupo foi a 3 instâncias, e não a 2 como previsto | Não é erro: a política só soma instâncias enquanto a média do grupo está acima do alvo, e às 23:25:42 ela ainda estava. A instância nova não recebeu o `stress-ng` (o Run Command só alcança as instâncias que existem no envio); a causa provável é a média ter continuado alta enquanto a instância nova fazia o boot e ainda estava no warm-up de 300 s. Os valores de CPU do grupo nesse intervalo não foram guardados. O máximo de 3 limita esse efeito |
| O gatilho de memória não disparou no primeiro teste: a memória só foi de 24% para 31% | O `--vm-bytes 60%` do `stress-ng` é 60% da memória **livre**, que na instância era pouca por causa do cache de disco. Trocado por um tamanho fixo, `--vm-bytes 1150M --vm-keep --vm-hang 0`, que leva o total a cerca de 85% (seção 7.5). O `list-command-invocations --details` e o máximo de `mem_used_percent` no intervalo mostraram a causa. Na repetição, às 00:24 UTC de 09/12, a memória foi a 81% e a política lançou a segunda instância às 00:28:13 |
| Os alarmes baixos apareceram em `INSUFFICIENT_DATA` logo depois da criação | Esperado: eles avaliam 15 minutos de dados. Passam a `OK` ou `ALARM` depois disso |
| O limiar do alarme baixo de CPU mudou de 72 para 56 durante o teste | Esperado: o Auto Scaling recalcula o limiar do scale-in conforme a capacidade do grupo |

### Se a instância não ficar saudável

O primeiro lugar a olhar é o log do boot, que fica no CloudWatch mesmo depois de a instância ser substituída:

```bash
aws logs tail /proto2/app --since 30m --log-stream-name-prefix user-data/
```

Para o ASG parar de substituir a instância enquanto se investiga pelo Session Manager (e voltar ao normal depois):

```bash
aws autoscaling suspend-processes --auto-scaling-group-name proto2-asg-app \
  --scaling-processes HealthCheck ReplaceUnhealthy
aws autoscaling resume-processes --auto-scaling-group-name proto2-asg-app
```

| Sintoma | Onde olhar |
|---|---|
| O script para no bloco 0/7 com "Não há imagem ... no GHCR" | O workflow *Images* daquele commit ainda não terminou ou falhou no smoke test (GitHub → Actions) |
| O log do boot para em `aws ssm get-parameter` ou no `load-env.sh` | Permissões da `proto2-app-role` sobre `/proto2/prod*` (report 12) |
| O log do boot para no `git checkout` | O `IMAGE_TAG` não é um commit do repositório |
| `api` não fica saudável, com erro do Alembic ou de conexão | Regra 5432 do `proto2-sg-app` no `proto1-sg-db` (report 13) e `DATABASE_URL` |
| `api` reinicia com erro de validação da configuração | Algum parâmetro de `/proto2/prod/` ausente ou inválido (ex.: `CSRF_TRUSTED_ORIGINS` sem HTTPS) |
| Containers saudáveis na instância, alvo `unhealthy` no target group | Regra de entrada 80 do `proto2-sg-app` a partir do `proto2-sg-alb` (report 13) |
| Containers não iniciam, com erro do driver de log | `CloudWatchAgentServerPolicy` na role ou o log group `/proto2/app` |
| Sem `mem_used_percent` no CloudWatch | `sudo systemctl status amazon-cloudwatch-agent` e o aviso no fim do log do boot |

## 11. Como desfazer

Se o script parar no meio, a próxima execução aborta no bloco 0/7 ao encontrar o launch template ou o ASG. Para recomeçar, apagar na ordem abaixo (o report 08 consolida o teardown):

```bash
# 1. ASG, com as instâncias, as políticas, os alarmes do target tracking e as ações agendadas
aws autoscaling delete-auto-scaling-group --auto-scaling-group-name proto2-asg-app --force-delete
# 2. Esperar o grupo sumir (as instâncias são encerradas)
aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names proto2-asg-app \
  --query 'length(AutoScalingGroups)' --output text
# 3. Launch template
aws ec2 delete-launch-template --launch-template-name proto2-lt-app
# 4. Log group (apaga os logs)
aws logs delete-log-group --log-group-name /proto2/app
```

Sem o grupo, a CloudFront volta a responder 503. O `IMAGE_TAG` não é apagado aqui: é do deploy (#87). A migração aplicada no RDS não é desfeita, e a `proto1-app` não deve ser religada depois dela (seção 2).

## 12. Referências

- [Launch templates do EC2 Auto Scaling](https://docs.aws.amazon.com/autoscaling/ec2/userguide/launch-templates.html)
- [Usar um parâmetro do Systems Manager no lugar do ID da AMI](https://docs.aws.amazon.com/autoscaling/ec2/userguide/using-systems-manager-parameters.html)
- [Políticas de target tracking](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-scaling-target-tracking.html)
- [Health checks do Elastic Load Balancing no Auto Scaling](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-health-checks.html)
- [Ações agendadas](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-scheduled-scaling.html)
- [Modo unlimited das instâncias burstable](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/burstable-performance-instances-unlimited-mode.html)
- [Arquivo de configuração do CloudWatch Agent](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Agent-Configuration-File-Details.html)
- [Driver de log awslogs do Docker](https://docs.docker.com/engine/logging/drivers/awslogs/)
- [Run Command do Systems Manager](https://docs.aws.amazon.com/systems-manager/latest/userguide/run-command.html)

<!-- NUNCA incluir: senhas, access keys, JWT_SECRET, DATABASE_URL completa. IDs de recursos e o Account ID podem aparecer. -->
