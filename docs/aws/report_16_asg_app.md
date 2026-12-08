# Report 16 — Launch template e Auto Scaling da aplicação

| Campo | Valor |
|---|---|
| Responsável | Jailson Zarur |
| Issue | #85 |
| Data | <!-- PREENCHER: AAAA-MM-DD da execução --> |
| Projeto (AWS Settings) | `proto-tes` |
| Região | `us-east-2` (Ohio) |
| Como foi criado | Script `infra/scripts/16_asg_app.sh` no CloudShell (seção 4) |
| Script relacionado | `infra/scripts/16_asg_app.sh` (usa `00_env.sh` e `lib.sh`, com `PROJECT=proto2`); `infra/ec2/user-data-app.sh`, `infra/ec2/cloudwatch-agent.json` e `docker-compose.app.yml` |

> **Estado deste report:** o script, o user data, o compose e a configuração do agente estão prontos e testados fora da AWS (seção 7.1). A execução no CloudShell, os IDs, as saídas e os prints entram nos trechos marcados com `PREENCHER`.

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

**`proto1-app` parada antes da primeira instância.** O RDS é compartilhado, e a primeira instância deste grupo aplica a migração da sprint 2 (`6a2396e933d3`). Se a `proto1-app` reiniciar depois disso, o Alembic dela não reconhece a revisão nova e o container entra em laço (ARQ §9.5, ADR-027). Por isso ela é parada antes de rodar o script; a PoC da CloudFront (`proto2-cdn-poc`) e o endereço `52-15-241-143.sslip.io` saem do ar junto. O resto do cutover (liberar o `proto1-eip` e remover a regra do `proto1-sg-web` no `proto1-sg-db`) fica no report 18 (#87), depois de a aplicação nova estar validada.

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
- **baixo:** a métrica abaixo de 72% (90% do alvo) por 15 minutos → remove uma. O scale-in é lento de propósito, para o grupo não ficar oscilando.

Com as duas políticas ativas, o grupo cresce se **qualquer uma** pedir e só encolhe quando **as duas** permitem. Foram mantidas separadas, e não uma métrica combinada, porque a ERS pede o gatilho em "CPU ou RAM acima de 80%".

### Ações agendadas (ADR-032)

| Ação | Quando (Brasília) | Efeito |
|---|---|---|
| `proto2-app-noite` | todo dia às 00:00 | mínimo 0, desejada 0 |
| `proto2-app-manha` | todo dia às 07:00 | mínimo 1, desejada 1 |

O mínimo acompanha a desejada, senão o grupo voltaria a 1 sozinho. Com o grupo em 0 a CloudFront responde 503 (o ALB sem alvos). As horas mudam com `STOP_HOUR` e `START_HOUR`; `NIGHTLY_SCHEDULE=0` não cria as ações. Para escalar à mão, ver a seção 8.

### Convenções

Recursos novos com prefixo `proto2-` e tags `Project=proto2` e `Owner` (ADR-019): launch template, ASG (tags sem propagação; as instâncias recebem as do template) e log group. Políticas de escala, alarmes do target tracking e ações agendadas não aceitam tags pelo script; o nome identifica o projeto.

## 4. Passo a passo

<!-- PREENCHER depois da execução: data, saídas e prints. Sugestão de prints:
  report_16_asg_app_01_launch_template.png  (EC2 → Launch templates → proto2-lt-app → versão 1: tipo, créditos unlimited, IMDSv2, sem key pair)
  report_16_asg_app_02_asg.png              (EC2 → Auto Scaling groups → proto2-asg-app → Details: 1/1/3, subnets, health check ELB)
  report_16_asg_app_03_politicas.png        (aba Automatic scaling: as duas políticas e as ações agendadas)
  report_16_asg_app_04_target_group.png     (EC2 → Target groups → proto2-tg-app → Targets: instância healthy)
  report_16_asg_app_05_aplicacao.png        (navegador em https://d650hdzjflpz8.cloudfront.net, logado)
  report_16_asg_app_06_memoria.png          (CloudWatch → Metrics → CWAgent → AutoScalingGroupName: mem_used_percent)
  report_16_asg_app_07_session_manager.png  (Session Manager na instância, com docker compose ps)
  report_16_asg_app_08_alarme_cpu.png       (CloudWatch → Alarms: TargetTracking-...-AlarmHigh em ALARM durante o stress-ng)
  report_16_asg_app_09_atividades.png       (aba Activity: launch da segunda instância e, depois, o terminate)
  report_16_asg_app_10_grafico.png          (CloudWatch: CPU média do grupo e GroupInServiceInstances no teste)
  report_16_asg_app_11_logs.png             (CloudWatch Logs → /proto2/app: streams api/, web/ e user-data/)
-->

Preparação no CloudShell: o repositório atualizado, o responsável, a `proto1-app` parada e o `IMAGE_TAG` (seção 2).

```bash
cd ~/aws-prototype && git fetch origin && git switch dev && git pull --ff-only
export OWNER=Jailson AWS_PAGER=""
aws ssm get-parameter --name /proto2/prod/IMAGE_TAG --with-decryption --query Parameter.Value --output text
```

Execução (com `bash`, num processo separado: o `fail()` do `lib.sh` não encerra a sessão do CloudShell). O script espera até 10 min pela primeira instância saudável:

```bash
bash infra/scripts/16_asg_app.sh
```

```text
<!-- PREENCHER: saída dos blocos 0/7 a 6/7 -->
```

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

<!-- PREENCHER: IDs reais -->

| Recurso | Nome | ID / ARN | Tags |
|---|---|---|---|
| Launch template | `proto2-lt-app` | `lt-...` | `Project=proto2`, `Owner=Jailson` |
| Auto Scaling group | `proto2-asg-app` | — | `Project=proto2`, `Owner=Jailson` |
| Política de escala | `proto2-app-cpu-80` | ARN no `describe-policies` | — |
| Política de escala | `proto2-app-mem-80` | ARN no `describe-policies` | — |
| Alarmes do target tracking | `TargetTracking-proto2-asg-app-AlarmHigh-...` e `-AlarmLow-...` (2 por política) | criados e apagados pelo Auto Scaling | — |
| Ações agendadas | `proto2-app-noite` e `proto2-app-manha` | — | — |
| Log group | `/proto2/app` (7 dias) | — | `Project=proto2`, `Owner=Jailson` |

Nenhum recurso existente foi modificado. As instâncias (`proto2-app`) e os volumes (`proto2-app-root`) são criados e apagados pelo ASG. A `proto1-app` foi parada antes da execução (seção 2).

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
<!-- PREENCHER: tabelas do bloco 7/7 e a linha do /api/health pela CloudFront -->
```

**Aceite:** a aplicação abre por `https://d650hdzjflpz8.cloudfront.net`, servida pelo ASG. Cadastro, login, uma escrita (edição do perfil, que exige o CSRF) e logout pelo navegador.

```text
<!-- PREENCHER: resultado do teste pelo navegador + print 05 -->
```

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
<!-- PREENCHER -->
```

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

Esperado: valores entre 20% e 50% com o app parado e quatro alarmes (alto e baixo de cada política). Os alarmes baixos ficam em ALARM com o grupo no mínimo, o que é normal: não há o que remover.

```text
<!-- PREENCHER -->
```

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

Esperado: alarme alto de CPU em ALARM depois de 3 min acima de 80% → atividade *Launching a new EC2 instance* → segunda instância InService e `healthy` em menos de 5 min (RNF-05). Com a segunda instância ociosa, a média cai para perto de 50% e o grupo para em 2. Cerca de 15 min depois do fim do `stress-ng`, o alarme baixo remove uma instância e o grupo volta a 1.

**Memória.** Com o grupo de volta a 1 instância:

```bash
aws ssm send-command --document-name AWS-RunShellScript \
  --targets "Key=tag:aws:autoscaling:groupName,Values=proto2-asg-app" \
  --parameters 'commands=["dnf install -y stress-ng","stress-ng --vm 1 --vm-bytes 60% --vm-keep --timeout 600s"]' \
  --query Command.CommandId --output text
```

O `--vm-bytes 60%` soma-se ao uso de base da instância (seção 7.4); ajustar para o total passar de 80% sem chegar a 100%, onde o sistema começaria a matar processos.

```text
<!-- PREENCHER: horários (início, ALARM, launch, InService, fim, terminate) dos dois testes + prints 08 a 10 -->
```

### 7.6 Logs

```bash
aws logs describe-log-streams --log-group-name /proto2/app \
  --query 'logStreams[].logStreamName' --output text
aws logs tail /proto2/app --since 10m --log-stream-name-prefix api/
```

Esperado: streams `api/<instância>`, `web/<instância>` e `user-data/<instância>`.

```text
<!-- PREENCHER -->
```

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
    --scheduled-action-name proto2-app-noite --recurrence "0 0 * * *" \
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
| `t3.small` | US$ 0,0208/h por instância | 1 instância, ~17 h por dia com a escala agendada: ~US$ 0,35/dia |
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

<!-- PREENCHER com o que aparecer na execução -->

| Problema | Solução |
|---|---|
| | |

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
