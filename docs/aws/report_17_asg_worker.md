# Report 17 — Auto Scaling dos workers pela fila

| Campo | Valor |
|---|---|
| Responsável | José Victor |
| Issue | #86 |
| Data | 2026-12-07 (verificação ponta a ponta com vídeo em 2026-12-08) |
| Projeto (AWS Settings) | `proto-tes` |
| Região | `us-east-2` (Ohio) |
| Como foi criado | Script `infra/scripts/17_asg_worker.sh`, pelo AWS CLI autenticado com o próprio login (seção 4) |
| Script relacionado | `infra/scripts/17_asg_worker.sh` (usa `00_env.sh` e `lib.sh`, com `PROJECT=proto2`); `infra/ec2/user-data-worker.sh` e `docker-compose.worker.yml` |

## 1. Objetivo

Ligar os workers de processamento de mídia só quando há trabalho. Vídeos e áudios enviados viram mensagens na `proto2-media-jobs` (report 11); o worker (#72) busca cada mensagem, roda o FFmpeg/ffprobe e grava o resultado. Este report cria o grupo de instâncias que executa esse worker e a regra que decide quantas instâncias ficam ligadas:

- **`proto2-lt-worker`** (launch template): como cada instância nasce, com tipo `c7i-flex.large`, `proto2-sg-worker`, `proto2-worker-role`, IMDSv2 e o user data que sobe o container do worker;
- **`proto2-asg-worker`** (Auto Scaling group): de **0 a 3** instâncias nas subnets públicas A e B;
- **escala pela fila**: o alarme `proto2-worker-backlog-high` liga 1, 2 ou 3 instâncias conforme as mensagens esperando; o `proto2-worker-backlog-empty` desliga tudo depois de 10 min de fila vazia;
- **ações agendadas** com mínimo 1 no dia da apresentação e no do teste de carga, para não esperar a partida a frio;
- **log group `/proto2/worker`**, para os logs dos jobs sobreviverem às instâncias, que são descartáveis.

## 2. Pré-requisitos

| Recurso | Report | Como o script encontra |
|---|---|---|
| `proto1-vpc` (`vpc-0e3944afb658f063f`), `proto1-public-a` (`subnet-020460f423e4aa900`) e `proto1-public-b` (`subnet-030019050f42c15e0`) | 01 (#17) | Tag `Name` |
| `proto2-media-jobs` (e a DLQ, pelo redrive) | 11 (#80) | `get-queue-url` pelo nome |
| `proto2-worker-role` (instance profile, com `AmazonSSMManagedInstanceCore` e `CloudWatchAgentServerPolicy`) e `/proto2/prod/*` | 12 (#81) | Nome do instance profile; o script confere as duas policies |
| `proto2-sg-worker` (`sg-0cf3cbd4c92f10d5c`, sem entrada) e a regra 5432 no `proto1-sg-db` | 13 (#82) | Nome do SG dentro da `proto1-vpc` |
| Imagem `ghcr.io/vickminari/aws-prototype-worker:<sha>` | #65 | Pelo `IMAGE_TAG`, no user data |
| Parâmetro `/proto2/prod/IMAGE_TAG` | #87 (atualizado pelo `18_deploy.sh`) | O script para se ele não existir |

**`IMAGE_TAG`.** O user data faz checkout desse SHA e baixa a imagem do worker com a mesma tag, então o SHA precisa (1) ter imagens publicadas no GHCR e (2) conter o `docker-compose.worker.yml`, que nasce nesta issue. Enquanto o PR da #86 não entra na `dev`, nenhum SHA da `dev` atende ao item 2. Para executar este report antes do merge:

1. publicar as imagens do último commit da branch pelo disparo manual do `images.yml` (o job publish roda em `workflow_dispatch`, depois do smoke test):

   ```bash
   gh workflow run images.yml --ref infra/86-asg-worker
   ```

2. gravar esse SHA no parâmetro (SecureString, como os demais de `/proto2/prod/`, ARQ §8.14). Se o parâmetro já existir com o SHA usado pelo app (#85), avisar a equipe antes: o app usa o mesmo `IMAGE_TAG`.

   ```bash
   # Parâmetro ainda não existe: cria com as tags
   aws ssm put-parameter --name /proto2/prod/IMAGE_TAG --type SecureString \
     --value <sha-completo> --tags Key=Project,Value=proto2 Key=Owner,Value=<nome>
   # Já existe: só troca o valor (--overwrite não aceita --tags)
   aws ssm put-parameter --name /proto2/prod/IMAGE_TAG --value <sha-completo> --overwrite
   ```

Depois do merge, o `IMAGE_TAG` passa a ser um SHA da `dev` com os dois arquivos compose, o do worker e o do app (#85): quem roda o `16_asg_app.sh` faz essa troca primeiro (report 16, seção 2), e daí em diante o deploy (#87) a repete a cada versão.

## 3. Decisões e configurações

### Launch template `proto2-lt-worker`

| Configuração | Valor | Por quê |
|---|---|---|
| AMI | `resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64` | O launch template resolve o parâmetro público a cada instância nova: sempre o Amazon Linux 2023 mais recente, sem editar o template |
| Tipo | `c7i-flex.large` (2 vCPU, 4 GB) | Não é burstable: a transcodificação usa 100% da CPU por minutos sem gastar créditos (ADR-028). Conferido como permitido no plano gratuito (report 09) |
| SG | `proto2-sg-worker` | Sem nenhuma regra de entrada; o worker só faz conexões de saída (SQS, S3, RDS, SSM, CloudWatch, GHCR) |
| IAM | instance profile `proto2-worker-role` | S3 em `users/*`, consumo da fila e leitura de `/proto2/prod*`, sem chaves na máquina (report 12) |
| IMDS | v2 obrigatório, hop limit 2 | O worker roda em container: com hop limit 1 a resposta do metadata não chega a ele e o boto3 ficaria sem as credenciais da role (ADR-013) |
| Disco | 20 GB gp3, criptografado, apagado com a instância | Imagem do worker com FFmpeg + diretório temporário de um vídeo de até 100 MB e suas versões |
| Key pair | nenhum | Acesso só pelo Session Manager (ADR-004) |
| User data | `infra/ec2/user-data-worker.sh` | Docker + Compose → clone em `/opt/proto2` → `load-env.sh` (`/proto2/prod/`) → checkout do `IMAGE_TAG` → `docker compose -f docker-compose.worker.yml pull` e `up -d` |
| Tags | instância `proto2-worker`, volume `proto2-worker-root`, `Project=proto2`, `Owner` | As instâncias são criadas pelo ASG; as tags vêm do template |

### `docker-compose.worker.yml`

| Configuração | Valor | Por quê |
|---|---|---|
| Imagem | `ghcr.io/vickminari/aws-prototype-worker:${IMAGE_TAG}` | Nada é construído na instância (ADR-025); sem `IMAGE_TAG` o compose falha com mensagem clara |
| `RUN_MIGRATIONS` | `0` | Só a API aplica migrações (ADR-027) |
| `ENVIRONMENT` | não fixado (padrão do backend) | Só decide o cookie da API e exige `CSRF_TRUSTED_ORIGINS` com HTTPS, que o worker não usa; fixar `prod` impediria o worker de subir antes da CloudFront (#84) (ADR-035) |
| `stop_grace_period` | 60 s | Parado no long polling, o worker leva até 20 s para ver o `SIGTERM`; com job, devolve a mensagem e sai na hora |
| `restart` | `unless-stopped` | O worker volta sozinho se o container cair ou a instância reiniciar |
| Logs | driver `awslogs`, grupo `/proto2/worker`, stream = ID da instância | O log de um job continua no CloudWatch depois que o scale-in encerra a instância |

### Auto Scaling group `proto2-asg-worker`

| Configuração | Valor | Por quê |
|---|---|---|
| Capacidade | mínima **0**, desejada 0, máxima 3 | Sem trabalho, nenhuma instância ligada (ADR-032); 3 limita o custo e as conexões ao RDS (ADR-027) |
| Subnets | `proto1-public-a` e `proto1-public-b` | Duas AZs; subnets públicas sem entrada da internet, porque a VPC não tem NAT (ADR-026) |
| Health check | EC2, grace de 300 s | O worker não recebe tráfego: não há target group nem health check HTTP |
| Versão do template | `$Latest` | Uma versão nova do template vale para as próximas instâncias |
| Métricas do grupo | habilitadas, 1 min | `GroupDesiredCapacity` e `GroupInServiceInstances` no CloudWatch, sem custo: são o gráfico da verificação |

### Escala

| Item | Valor |
|---|---|
| Scale-out | Alarme `proto2-worker-backlog-high`: `ApproximateNumberOfMessagesVisible` (Maximum, 1 min) ≥ 1 em 1 período → política `proto2-worker-scale-out`, step scaling com **capacidade exata**: 1–3 mensagens → 1 instância; 4–7 → 2; 8 ou mais → 3. Warm-up de 300 s |
| Scale-in | Alarme `proto2-worker-backlog-empty`: `visíveis + NotVisible` (metric math) = 0 em 10 períodos de 1 min → política `proto2-worker-scale-in`, capacidade exata 0 |
| Dados ausentes | `high`: não dispara (fila sem métrica = sem mensagens). `empty`: conta como vazia |
| Ações agendadas | `proto2-worker-apresentacao-inicio/-fim`: mínimo 1 das 08:00 às 22:00 (Brasília) de 09/12; o mesmo para o teste de carga com `LOAD_TEST_DAY` (seção 8) |

**Por que escalar pela fila e não pela CPU.** A CPU mede esforço, não demanda. Um único vídeo leva o FFmpeg a 100% da CPU por minutos: uma política por CPU criaria instâncias novas mesmo sem nenhum outro vídeo esperando, e elas ficariam ociosas. Além disso, com o mínimo 0 não existe instância para medir CPU, então nada faria o grupo sair de 0. O número de mensagens na fila é a demanda real e existe mesmo com o grupo vazio (ADR-021).

**Degraus com capacidade exata.** Os intervalos do step scaling são relativos ao limiar do alarme (1): `[0, 3)` → 1, `[3, 7)` → 2, `[7, ∞)` → 3, ou seja, 1–3, 4–7 e 8+ mensagens visíveis. Com *capacidade exata*, o alarme diz quantas instâncias quer, em vez de somar ou subtrair; enquanto ele está em ALARM, a política é reavaliada a cada minuto, e repetir o mesmo valor não muda nada. Quando os workers pegam as mensagens, elas deixam de ser visíveis e o alarme volta a OK sem mexer no grupo: quem desliga é o alarme `empty`.

**Por que o scale-in conta as mensagens em processamento.** Uma mensagem recebida pelo worker fica invisível (`NotVisible`) até ser apagada. Se o scale-in olhasse só as visíveis, a fila pareceria vazia durante a transcodificação, e o ASG desligaria o worker no meio do job. Somando as duas, o grupo só vai a 0 depois de 10 min sem nada esperando **e** nada em andamento.

**Efeito colateral dos degraus.** Com 8 vídeos o grupo vai a 3; quando as visíveis caem para 4–7, a política pede 2, e o ASG encerra uma instância que pode estar no meio de um job. Esse job não se perde: o `SIGTERM` o devolve à fila (abaixo) e outro worker o refaz do início. O custo é o trabalho repetido de um job por degrau de descida, aceitável no volume do protótipo.

**Partida a frio (~3–4 min).** Com o grupo em 0, o primeiro vídeo espera:

| Etapa | Tempo aproximado |
|---|---|
| Métrica do SQS chega ao CloudWatch e o alarme `high` dispara | ~1–2 min (métrica de 1 min) |
| ASG lança a instância e o Amazon Linux inicia | ~1 min |
| User data: `dnf install docker`, Compose, `git clone`, `load-env.sh` e `docker pull` da imagem do worker (~400 MB com FFmpeg) | ~1–2 min |
| Worker no ar: o long polling recebe a mensagem | segundos |

Ressalva da AWS: uma fila **inativa** por cerca de 6 horas (nenhuma mensagem nem chamada) para de publicar métricas, e elas podem levar até ~15 min para voltar. Com o mínimo 0 isso acontece de madrugada, e o primeiro vídeo do dia pode esperar mais que 4 min (medir na verificação; RNF-06 pede < 5 min). Por isso o mínimo 1 nas ações agendadas da apresentação e do teste de carga: o worker fazendo polling mantém a fila ativa e não há partida a frio.

**Encerramento seguro (SIGTERM, #72).** No scale-in, o ASG encerra a instância; o desligamento do sistema para o Docker, que manda `SIGTERM` ao worker e espera o `stop_grace_period` (60 s):

1. o worker para de pedir mensagens;
2. se havia job em andamento, interrompe o FFmpeg (`JobInterrupted`) e chama `ChangeMessageVisibility` com 0: a mensagem volta à fila **na hora**, sem esperar os 30 min do visibility timeout;
3. o container sai com código 0.

Como o processamento é idempotente (ARQ §5.10, item 3), o próximo worker refaz o job do início sem duplicar versões. Se a instância morrer sem esse caminho (falha de hardware), a mensagem volta sozinha depois do visibility timeout. Na prática, o scale-in normal só acontece com a fila vazia há 10 min, então não há job a devolver; o `SIGTERM` importa nos degraus de descida (acima) e no instance refresh do deploy (#87).

### Convenções

Recursos novos com prefixo `proto2-` e tags `Project=proto2` e `Owner` (ADR-019): launch template, ASG (tags sem propagação; as instâncias recebem as do template), alarmes e log group. Políticas de escala e ações agendadas não aceitam tags; o nome identifica o projeto.

## 4. Passo a passo

Antes do script, as imagens da branch foram publicadas e o `IMAGE_TAG` foi criado com o último commit dela (seção 2), em 2026-12-07:

```text
gh workflow run images.yml --ref infra/86-asg-worker
  → run 47946317347: smoke test das 3 imagens e publicação no GHCR com sucesso (c66d64e6bdfd549f2af57fdade7763749bc62dd0)
aws ssm put-parameter --name /proto2/prod/IMAGE_TAG --type SecureString   --value c66d64e6bdfd549f2af57fdade7763749bc62dd0 --tags Key=Project,Value=proto2 Key=Owner,Value=Victor
  → Version 1
```

O script rodou pelo AWS CLI da máquina do responsável, autenticado com o próprio login do projeto (`aws login`, role temporária, sem access key), no Git Bash do Windows. O Git Bash converte argumentos que começam com `/` em caminhos do Windows (`/proto2/prod/IMAGE_TAG` virava `C:/Program Files/Git/proto2/...`), por isso as variáveis abaixo (seção 10). No CloudShell elas não são necessárias.

```bash
git switch infra/86-asg-worker
export OWNER=Victor AWS_PAGER="" MSYS_NO_PATHCONV=1 TMPDIR="C:/Users/<usuario>/AppData/Local/Temp"
bash infra/scripts/17_asg_worker.sh
```

```text
==> 0/7 Localizando rede, SG, role, fila e IMAGE_TAG
    VPC_ID=vpc-0e3944afb658f063f
    SUBNET_PUBLIC_A_ID=subnet-020460f423e4aa900
    SUBNET_PUBLIC_B_ID=subnet-030019050f42c15e0
    SG_WORKER_ID=sg-0cf3cbd4c92f10d5c
Região: us-east-2 · Fila: proto2-media-jobs · IMAGE_TAG: c66d64e6bdfd549f2af57fdade7763749bc62dd0 · Owner: Victor

==> 1/7 Log group /proto2/worker (retenção de 7 dias)

==> 2/7 Launch template proto2-lt-worker (c7i-flex.large)
    LT_WORKER_ID=lt-0855f22bc0248e9c1

==> 3/7 Auto Scaling group proto2-asg-worker (mínimo 0, máximo 3)

==> 4/7 Políticas proto2-worker-scale-out e proto2-worker-scale-in

==> 5/7 Alarmes proto2-worker-backlog-high e proto2-worker-backlog-empty

==> 6/7 Ações agendadas (mínimo 1)
    apresentacao: mínimo 1 de 2026-12-09T11:00:00Z a 2026-12-10T01:00:00Z (UTC)
    teste de carga: LOAD_TEST_DAY sem valor (comando na seção 8 do report 17)
```

O bloco 7/7 (verificação) está na seção 7.

No console, o resultado (2026-12-07):

![proto2-lt-worker, versão 1: AMI por resolve:ssm do Amazon Linux 2023, c7i-flex.large, proto2-sg-worker e nenhum key pair](img/report_17_asg_worker_01_launch_template.png)

![proto2-asg-worker, Details: limites 0 a 3 e o launch template proto2-lt-worker (Latest); desejada 1 porque o print foi tirado durante o teste da seção 7](img/report_17_asg_worker_02_asg_01.png)

![proto2-asg-worker, Details: subnets public-a e public-b (us-east-2a e 2b) e health check EC2 com grace de 300 s](img/report_17_asg_worker_02_asg_02.png)

![Automatic scaling: proto2-worker-scale-in (capacidade 0 pelo alarme empty) e proto2-worker-scale-out (1, 2 ou 3 instâncias pelo alarme high), warm-up de 300 s](img/report_17_asg_worker_03_politicas_01.png)

![Ações agendadas da apresentação: mínimo 1 no início e 0 no fim do dia 09/12](img/report_17_asg_worker_03_politicas_02.png)

![CloudWatch Alarms: proto2-worker-backlog-high e proto2-worker-backlog-empty com as ações habilitadas](img/report_17_asg_worker_04_alarmes_01.png)

## 5. Equivalente via AWS CLI

```bash
export OWNER=<SeuNome>
bash infra/scripts/17_asg_worker.sh
# opcional: LOAD_TEST_DAY=AAAA-MM-DD (e DEMO_DAY, se a apresentação mudar)
```

| Bloco | O que faz |
|---|---|
| `00_env.sh` / `lib.sh` | `export PROJECT=proto2` antes do `source`; `require_env` confere o CloudShell e o `OWNER` |
| 0/7 | Localiza a VPC, as subnets públicas, o `proto2-sg-worker`, o instance profile (e as duas policies gerenciadas), a fila e o `IMAGE_TAG`; aborta se o launch template ou o ASG já existirem |
| 1/7 | `create-log-group /proto2/worker` (se não existir) e `put-retention-policy` de 7 dias |
| 2/7 | `create-launch-template` com o JSON da seção 3 e o user data em base64 |
| 3/7 | `create-auto-scaling-group` (0/0/3, public-a/b, health check EC2) e `enable-metrics-collection` |
| 4/7 | `put-scaling-policy` das políticas de step scaling `scale-out` (1/2/3) e `scale-in` (0) |
| 5/7 | `put-metric-alarm` do `high` (métrica simples) e do `empty` (metric math `visiveis + em_processamento`), cada um com a política como ação |
| 6/7 | `put-scheduled-update-group-action`: mínimo 1 às 08:00 e 0 às 22:00 (Brasília) no `DEMO_DAY` e, se informado, no `LOAD_TEST_DAY`; datas que já passaram são puladas |
| 7/7 | Tabelas do ASG, das políticas, dos alarmes e das ações agendadas, e o comando do teste de escala |

O ID do launch template vai para `infra/.state/outputs.env` (`LT_WORKER_ID`), junto com os IDs de rede e do SG.

## 6. Recursos criados

| Recurso | Nome | ID / ARN | Tags |
|---|---|---|---|
| Launch template | `proto2-lt-worker` | `lt-0855f22bc0248e9c1` (versão 1) | `Project=proto2`, `Owner=Victor` |
| Auto Scaling group | `proto2-asg-worker` | — | `Project=proto2`, `Owner=Victor` |
| Política de escala | `proto2-worker-scale-out` | `scalingPolicy:ae67233b-c23c-4f1f-9578-4548c0a1b8a2` | — |
| Política de escala | `proto2-worker-scale-in` | `scalingPolicy:46472e4c-b19b-4397-833b-7406df3a5b75` | — |
| Alarme | `proto2-worker-backlog-high` | — | `Project=proto2`, `Owner=Victor` |
| Alarme | `proto2-worker-backlog-empty` | — | `Project=proto2`, `Owner=Victor` |
| Log group | `/proto2/worker` (7 dias) | — | `Project=proto2`, `Owner=Victor` |
| Ações agendadas | `proto2-worker-apresentacao-inicio` e `-fim` | — | — |

Nenhum recurso existente foi modificado. As instâncias (`proto2-worker`) e os volumes (`proto2-worker-root`) são criados e apagados pelo ASG.

## 7. Verificação

**Configuração** (bloco 7/7 do script):

```text
DescribeAutoScalingGroups
  Nome            proto2-asg-worker
  LaunchTemplate  proto2-lt-worker
  Min / Max       0 / 3
  Desejada        0
  HealthCheck     EC2
  Subnets         subnet-020460f423e4aa900,subnet-030019050f42c15e0

DescribePolicies
  proto2-worker-scale-in    StepScaling  ExactCapacity  alarme proto2-worker-backlog-empty
  proto2-worker-scale-out   StepScaling  ExactCapacity  alarme proto2-worker-backlog-high

DescribeAlarms (logo após a criação)
  proto2-worker-backlog-empty  INSUFFICIENT_DATA  → ...:policyName/proto2-worker-scale-in
  proto2-worker-backlog-high   INSUFFICIENT_DATA  → ...:policyName/proto2-worker-scale-out

DescribeScheduledActions
  proto2-worker-apresentacao-inicio  2026-12-09T11:00:00+00:00  Min 1
  proto2-worker-apresentacao-fim     2026-12-10T01:00:00+00:00  Min 0
```

Os alarmes começam em `INSUFFICIENT_DATA` e passam a ter estado no primeiro minuto com métrica; o `empty` já estava em ALARM minutos depois (fila vazia, grupo já em 0).

**Teste de escala com o ASG em 0** (sem depender do app): uma mensagem com um `file_id` que não existe no banco. Com as tabelas da sprint 2 no RDS, o worker a recebe, o service responde `skipped` (nada a processar) e a mensagem é apagada; o que se mede é o caminho completo da escala. Na execução de 2026-12-07 as tabelas ainda não existiam, e o teste acabou cobrindo também a DLQ (abaixo).

```bash
SQS_QUEUE_URL=$(aws sqs get-queue-url --queue-name proto2-media-jobs --query QueueUrl --output text)
date -u +%T   # horário do envio
aws sqs send-message --queue-url "$SQS_QUEUE_URL" \
  --message-body "{\"file_id\":\"$(cat /proc/sys/kernel/random/uuid)\",\"media_type\":\"video\"}"

# Acompanhar (repetir a cada minuto):
aws cloudwatch describe-alarms --alarm-name-prefix proto2-worker-backlog \
  --query 'MetricAlarms[].[AlarmName,StateValue]' --output text
aws autoscaling describe-scaling-activities --auto-scaling-group-name proto2-asg-worker \
  --max-items 3 --query 'Activities[].[StartTime,StatusCode,Description]' --output text
```

Esperado: `high` em ALARM → atividade *Launching a new EC2 instance* → instância InService → mensagem consumida (visíveis e em processamento = 0) → 10 min depois `empty` em ALARM → *Terminating EC2 instance* → grupo em 0.

Resultado (2026-12-07, UTC; horários do histórico do alarme, das atividades do ASG e do CloudWatch Logs):

| Horário | Evento | Desde o envio |
|---|---|---|
| 23:55:47 | `send-message` com `file_id` `a7f62961-f119-4619-8291-3951d488fd7d` | — |
| 23:56:08 | `proto2-worker-backlog-high`: INSUFFICIENT_DATA → OK (o ponto com a mensagem ainda não tinha chegado) | 0:21 |
| 23:58:08 | `high`: OK → **ALARM**; política `proto2-worker-scale-out` executada, desejada 0 → 1 | 2:21 |
| 23:58:16 | ASG lança `i-0c0277b4d6d93fd71` (*Launching a new EC2 instance*) | 2:29 |
| 23:59:32 | `Worker pronto (fila: SqsQueueService)` no log `/proto2/worker`, credenciais da `proto2-worker-role`; mensagem recebida (recebimento 1 de 3) | **3:45** |

Do envio ao worker com a mensagem: **3 min 45 s**, dentro do RNF-06 (< 5 min). A maior parte é o atraso da métrica do SQS até o alarme (2 min 21 s); o user data inteiro (Docker, Compose, clone, `.env`, pull da imagem) levou 1 min 16 s.

![Histórico do proto2-worker-backlog-high: criado às 23:55:06, OK às 23:56:08, ALARM às 23:58:08 com a política proto2-worker-scale-out executada, e OK às 00:02:08, quando o worker já tinha recebido a mensagem](img/report_17_asg_worker_04_alarmes_02.png)

![Gráfico do proto2-worker-backlog-high: ApproximateNumberOfMessagesVisible em 1 de ~23:56 a ~23:59 e o alarme em ALARM (vermelho) nesse trecho](img/report_17_asg_worker_04_alarmes_03.png)

**Falha → DLQ.** O job falhou com `relation "media_objects" does not exist`: o RDS ainda não tem as tabelas da sprint 2, porque as migrações só rodam quando a API sobe (#85, #87), e não podem ser aplicadas antes de parar a `proto1-app` (ARQ §9.5). Para o worker é um erro transitório: a mensagem não é apagada e volta à fila depois do visibility timeout (30 min), a cada recebimento. Enquanto isso, o alarme `empty` fica em OK (a mensagem conta como em processamento) e o grupo continua com 1 instância.

Continuação (2026-12-08, UTC):

| Horário | Evento | Desde o envio |
|---|---|---|
| 00:29:32 | Recebimento 2 de 3, mesmo erro | 33:45 |
| 00:59:32 | Recebimento 3 de 3, mesmo erro; o worker tenta marcar o arquivo `failed` (`PROCESSING_ERROR`), mas esse `UPDATE` também falha por falta da tabela | 1:03:45 |
| 01:29:32–01:29:54 | Visibility timeout vence; no recebimento seguinte o redrive move a mensagem para a `proto2-media-jobs-dlq` (DLQ com 1 mensagem às 01:29:54; fila principal 0/0) | ~1:34 |
| 01:41:26 | `proto2-worker-backlog-empty`: OK → **ALARM** (10 períodos com visíveis + em processamento = 0); política `proto2-worker-scale-in` executada, desejada 1 → 0 | 1:45:39 |
| 01:41:34 | ASG seleciona `i-0c0277b4d6d93fd71` para encerrar (*Terminating EC2 instance*) | 1:45:47 |
| 01:41:36 | Log do worker: `Sinal SIGTERM recebido; encerrando` | 1:45:49 |
| 01:41:53 | Log do worker: `Worker encerrado` (17 s, dentro dos 60 s do `stop_grace_period`) | 1:46:06 |
| 01:42:16 | Atividade de término concluída; grupo em 0 desejadas / 0 instâncias | 1:46:29 |

Resultado: os três recebimentos acontecem a cada 30 min (visibility timeout), a mensagem vai para a DLQ depois do 3º, como configurado no report 11 (`maxReceiveCount` 3), e o scale-in acontece ~12 min depois de a fila esvaziar (10 períodos de 1 min mais o atraso da métrica). O encerramento é limpo: o worker recebe o SIGTERM do Docker e sai sem job em andamento. A instância ficou ligada 1 h 44 min (23:58:16 a 01:42:16), quase toda esperando os recebimentos da mensagem com falha; com o banco pronto, o job teria terminado no 1º recebimento e o grupo voltaria a 0 cerca de 12 min depois.

![Activity history do proto2-asg-worker: Launching i-0c0277b4d6d93fd71 às 23:58:18 UTC pelo alarme high (desejada 0 → 1) e Terminating às 01:41:34 UTC pelo alarme empty (desejada 1 → 0), as duas com status Successful](img/report_17_asg_worker_05_atividades.png)

![Gráfico do proto2-worker-backlog-empty em UTC: visíveis + em processamento em 1 de ~23:56 a ~01:29 (a mensagem entre os recebimentos) e em 0 depois que ela vai para a DLQ; na faixa de estado, OK durante o teste e ALARM a partir de 01:41](img/report_17_asg_worker_06_grafico.png)

Observação: ao ser criado (23:55:26), o `empty` foi direto para ALARM (sem dados = violando; o trecho vermelho curto no início da faixa de estado) e executou a política com o grupo já em 0, o que não muda nada; às 23:58:26 voltou a OK, quando a mensagem passou a contar.

Conferência final por CLI: `proto2-media-jobs-dlq` com `ApproximateNumberOfMessages` = 1, `proto2-asg-worker` com 0/0, `empty` em ALARM e `high` em OK. A mensagem de teste fica na DLQ até o purge do teardown (report 08), ou pode ser apagada com `aws sqs purge-queue` na DLQ.

Na instância, enquanto ela existe (Session Manager, sem porta 22):

```bash
sudo tail -n 30 /var/log/proto2-user-data.log
sudo docker compose -f /opt/proto2/docker-compose.worker.yml ps
```

E no CloudWatch Logs, `/proto2/worker`, stream com o ID da instância: `Worker pronto` e, com as tabelas no banco, `Job ignorado: arquivo ... não está aguardando processamento`. No teste, o stream `i-0c0277b4d6d93fd71` mostra o erro transitório do banco sem as tabelas:

![CloudWatch Logs, /proto2/worker, stream i-0c0277b4d6d93fd71: às 23:59:32 o job falha com relation "media_objects" does not exist](img/report_17_asg_worker_07_logs.png)

**Ponta a ponta com vídeo.** Feito em 2026-12-08, com o app no ar (#85) e o grupo em 0: um vídeo de 21,8 MB, 19 s em 1280 × 720 (`fechei o g.mp4`), enviado pela interface em `https://d650hdzjflpz8.cloudfront.net`. Horários de Brasília, do S3, do histórico dos alarmes, das atividades do ASG e do CloudWatch Logs:

| Horário | O que aconteceu | Desde o envio |
|---|---|---|
| 21:58:08 | Original gravado no S3 (`users/<usuário>/videos/c8a15ca9-1654-490c-b248-b5e8ecd36387/original.mp4`); a conclusão do upload põe o job na fila | — |
| 22:00:08 | `proto2-worker-backlog-high`: OK → **ALARM**; política `proto2-worker-scale-out`, desejada 0 → 1 | 2:00 |
| 22:00:11 | ASG lança `i-0ec7404e32fd44a1a` (*Launching a new EC2 instance*) | 2:03 |
| 22:00:26 | `proto2-worker-backlog-empty`: ALARM → OK | 2:18 |
| 22:01:35 | `Worker pronto (fila: SqsQueueService)` e `Job do arquivo c8a15ca9-... (recebimento 1 de 3)` no log `/proto2/worker` | **3:27** |
| 22:01:42 | `Job do arquivo c8a15ca9-... concluído: ready`; `480p.mp4` e `thumb.jpg` gravados no S3 (o 720p é o próprio original) | **3:34** |
| 22:04:08 | `proto2-worker-backlog-high`: ALARM → OK | 6:00 |
| 22:13:26 | `proto2-worker-backlog-empty`: OK → **ALARM** (10 períodos com visíveis + em processamento = 0); política `proto2-worker-scale-in`, desejada 1 → 0 | 15:18 |
| 22:13:32 | ASG seleciona `i-0ec7404e32fd44a1a` para encerrar (*Terminating EC2 instance*) | 15:24 |
| 22:13:33–22:13:35 | Log do worker: `Sinal SIGTERM recebido; encerrando` e `Worker encerrado` (2 s, sem job em andamento) | 15:27 |
| 22:13:54 | Atividade de término concluída; grupo em 0 desejadas / 0 instâncias | 15:46 |

Resultado: com o grupo em 0, do envio ao worker com a mensagem: **3 min 27 s**, e o vídeo ficou `ready` com **3 min 34 s**, dentro do RNF-06 (< 5 min). O processamento em si levou 7 s; o resto é o atraso da métrica do SQS até o alarme (2 min) e o boot da instância com o user data (~1 min 24 s). O grupo voltou a 0 cerca de 12 min depois do `ready`: os 10 min do alarme `empty` mais o atraso da métrica.

Este vídeo é de 19 s em 720p (versões 720p, o original, e 480p) e não serve de medição do **RNF-04**, feita a seguir.

**RNF-04: vídeo de 1 min em 1080p com o worker ligado.** Logo depois, o grupo foi posto em mínimo 1 à mão (`update-auto-scaling-group --min-size 1`, como a ação agendada da apresentação faz) para medir sem a partida a frio. Com o `Worker pronto` no log, um vídeo de 99,4 MB, 1:00 em 1920 × 1080 a 60 fps (`ironfist_mvp.mp4`), foi enviado pela interface por um usuário novo (a cota é de 100 MB por usuário). Horários de Brasília; os do navegador são aproximados, os demais vêm do S3 e do CloudWatch Logs:

| Horário | O que aconteceu |
|---|---|
| 22:19:07 | Mínimo 1: o ASG lança `i-083758536001ef531` |
| 22:20:23 | `Worker pronto (fila: SqsQueueService)` |
| ~22:21:20 | Envio iniciado no navegador |
| 22:22:13 | Original gravado no S3 (fim do upload) e, no mesmo segundo, `Job do arquivo 08bebe22-4e89-47c4-a0c3-892b2ac802a4 (recebimento 1 de 3)` |
| 22:23:16 | `720p.mp4` e `thumb.jpg` no S3; `Job ... concluído: ready` |
| 22:23:17 | `480p.mp4` no S3 |
| ~22:23:30 | Página do arquivo com o status Pronto (a página consulta a cada 5 s) |
| 22:25:14 | Mínimo de volta a 0 |
| 22:25:31 | O alarme `empty`, já em ALARM, leva a desejada a 0; o ASG encerra `i-083758536001ef531` |

Resultado: do fim do upload ao `ready`, **1 min 3 s**; do clique em enviar, ~**2 min** (o resto é o próprio upload de 99,4 MB do navegador direto ao S3). Dentro do **RNF-04** (< 3 min), com as três versões (1080p, que é o original, 720p e 480p) reproduzíveis no player, como pede o RF-2.10. A transcodificação das duas versões levou 63 s na `c7i-flex.large`.

![Página do arquivo ironfist_mvp.mp4 com o status Pronto, as propriedades (1:00, 1920 × 1080, 60 fps) e o seletor de qualidade com 1080p (original), 720p e 480p](img/report_17_asg_worker_11_rnf04_ready.png)

![Página do arquivo fechei o g.mp4 com o status Pronto, o player, as propriedades (19 s, 1280 × 720) e as versões 720p e 480p](img/report_17_asg_worker_08_video_ready.png)

![Activity history do proto2-asg-worker: Launching i-0ec7404e32fd44a1a às 22:00:12 pelo alarme high (desejada 0 → 1) e Terminating às 22:13:32 pelo alarme empty (desejada 1 → 0)](img/report_17_asg_worker_09_atividades_video.png)

![Gráfico do proto2-worker-backlog-high em UTC: ApproximateNumberOfMessagesVisible em 1 por volta de 01:00 e o alarme em ALARM nesse trecho](img/report_17_asg_worker_10_alarme_video.png)

**Mensagem com falha vai para a DLQ.** Já verificado acima, com uma falha real no worker (banco sem as tabelas): três recebimentos com 30 min de intervalo e a mensagem na `proto2-media-jobs-dlq` depois do 3º. Com o app no ar, a única diferença esperada é que o worker consegue marcar o arquivo `failed` no 3º recebimento.

## 8. Como conectar / integrar

- **Deploy (#87):** o `18_deploy.sh` grava o `IMAGE_TAG` e dispara `start-instance-refresh` também no `proto2-asg-worker` (se houver instâncias; com 0, a próxima já nasce com a tag nova). No refresh, o `SIGTERM` devolve o job em andamento à fila.
- **Teste de carga (#88):** criar a janela de mínimo 1 no dia do teste, sem rodar o script de novo:

  ```bash
  DAY=AAAA-MM-DD
  aws autoscaling put-scheduled-update-group-action --auto-scaling-group-name proto2-asg-worker \
    --scheduled-action-name proto2-worker-carga-inicio --min-size 1 \
    --start-time "$(date -u -d "$DAY 08:00 -0300" +%Y-%m-%dT%H:%M:%SZ)"
  aws autoscaling put-scheduled-update-group-action --auto-scaling-group-name proto2-asg-worker \
    --scheduled-action-name proto2-worker-carga-fim --min-size 0 \
    --start-time "$(date -u -d "$DAY 22:00 -0300" +%Y-%m-%dT%H:%M:%SZ)"
  ```

  Para medir o RNF-06 (escala a partir de 0), deixar o mínimo em 0 nessa parte do teste.
- **Ligar um worker à mão** (ex.: testar sem esperar a partida a frio) e devolver a 0 depois:

  ```bash
  aws autoscaling update-auto-scaling-group --auto-scaling-group-name proto2-asg-worker --min-size 1
  aws autoscaling update-auto-scaling-group --auto-scaling-group-name proto2-asg-worker --min-size 0
  ```

  Com o mínimo de volta a 0, o alarme `empty` desliga a instância quando a fila estiver vazia há 10 min.
- **Logs:** CloudWatch Logs → `/proto2/worker`, um stream por instância (ID da instância), retenção de 7 dias.

## 9. Custos

| Item | Preço de referência (`us-east-2`) | Uso previsto |
|---|---|---|
| `c7i-flex.large` | ~US$ 0,085/h | ~30 h ligada (testes, teste de carga e apresentação): ~US$ 3 |
| IPv4 público por instância | US$ 0,005/h | junto com as horas da instância: ~US$ 0,15 |
| EBS gp3 20 GB | US$ 0,08 por GB-mês | só enquanto a instância existe: centavos |
| Alarmes | US$ 0,10/mês por métrica; o `empty` (metric math com 2 métricas) conta 2 | ~US$ 0,30/mês, dentro dos 10 alarmes gratuitos |
| CloudWatch Logs | US$ 0,50/GB ingerido | poucos MB |
| Métricas do grupo e do SQS | gratuitas | — |
| Launch template, ASG, políticas e ações agendadas | gratuitos | — |

Com o mínimo 0, o grupo não custa nada parado. O total cabe na estimativa da ARQ §13 (~US$ 3 para os workers).

## 10. Problemas encontrados e soluções

| Problema | Solução |
|---|---|
| Rodando pelo Git Bash do Windows, `aws ssm get-parameter --name /aws/service/...` respondeu `ParameterNotFound` | O Git Bash (MSYS) converte argumentos que começam com `/` em caminhos do Windows. `MSYS_NO_PATHCONV=1` desliga a conversão; no CloudShell não acontece |
| `mktemp -d` do Git Bash devolve `/tmp/...`, que o `aws.exe` não encontra em `file://` | `TMPDIR` apontando para uma pasta do Windows (`C:/Users/<usuario>/AppData/Local/Temp`), assim o caminho vale para os dois lados |
| Nenhum commit da `dev` tinha o `docker-compose.worker.yml`, e o user data faz checkout do SHA de `IMAGE_TAG` | Imagens da branch publicadas por `workflow_dispatch` e `IMAGE_TAG` criado com o SHA dela (seção 2); depois do merge, o deploy (#87) troca pelo SHA da `dev`/`main` |

## 11. Como desfazer

Se o script parar no meio, a próxima execução aborta no bloco 0/7 ao encontrar o launch template ou o ASG. Para recomeçar, apagar na ordem abaixo (o report 08 consolida o teardown):

```bash
# 1. Alarmes (deixam de chamar as políticas)
aws cloudwatch delete-alarms --alarm-names proto2-worker-backlog-high proto2-worker-backlog-empty
# 2. ASG, com as instâncias, políticas e ações agendadas
aws autoscaling delete-auto-scaling-group --auto-scaling-group-name proto2-asg-worker --force-delete
# 3. Launch template (depois que o ASG sumir)
aws ec2 delete-launch-template --launch-template-name proto2-lt-worker
# 4. Log group (apaga os logs)
aws logs delete-log-group --log-group-name /proto2/worker
```

`--force-delete` encerra as instâncias que existirem (o `SIGTERM` devolve os jobs à fila). O `IMAGE_TAG` não é apagado aqui: é do deploy (#87).

## 12. Referências

- [Launch templates do EC2 Auto Scaling](https://docs.aws.amazon.com/autoscaling/ec2/userguide/launch-templates.html)
- [Usar um parâmetro do Systems Manager no lugar do ID da AMI](https://docs.aws.amazon.com/autoscaling/ec2/userguide/using-systems-manager-parameters.html)
- [Step scaling e simple scaling](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-scaling-simple-step.html)
- [Escalar com base no Amazon SQS](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-using-sqs-queue.html)
- [Ações agendadas](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-scheduled-scaling.html)
- [Alarmes com metric math](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Create-alarm-on-metric-math-expression.html)
- [Métricas do Amazon SQS no CloudWatch](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-available-cloudwatch-metrics.html)
- [Driver de log awslogs do Docker](https://docs.docker.com/engine/logging/drivers/awslogs/)
- [Métricas do grupo do Auto Scaling](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-metrics.html)

<!-- NUNCA incluir: senhas, access keys, JWT_SECRET, DATABASE_URL completa. IDs de recursos e o Account ID podem aparecer. -->
