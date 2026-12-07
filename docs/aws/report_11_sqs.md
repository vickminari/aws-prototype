# Report 11 — Fila SQS de processamento e DLQ

| Campo | Valor |
|---|---|
| Responsável | Gabriel Lopes |
| Issue | #80 |
| Data | 2026-12-07 |
| Projeto (AWS Settings) | `proto-tes` |
| Região | `us-east-2` (Ohio) |
| Como foi criado | Console da AWS (seção 4) |
| Script relacionado | `infra/scripts/11_sqs.sh` (equivalente CLI; usa `00_env.sh` e `lib.sh`) |

## 1. Objetivo

Criar a fila que liga a API aos workers de processamento de mídia (ADR-021). Quando o
upload de um vídeo ou áudio é concluído, a API publica `{"file_id", "media_type"}` em
`proto2-media-jobs` e responde na hora; um worker busca a mensagem, roda o
FFmpeg/ffprobe e só então a apaga. A fila desacopla os dois lados: absorve picos de
upload, distribui o trabalho entre os workers e serve de métrica para o Auto Scaling
deles (#86).

A `proto2-media-jobs-dlq` (*dead-letter queue*) recebe as mensagens que falharam três
vezes, para que um arquivo problemático não seja reprocessado para sempre.

## 2. Pré-requisitos

- Report 09 (#63): créditos e plano gratuito conferidos; o SQS foi testado como
  permitido (fila `proto2-teste-permissao`, criada e apagada).
- Acesso ao projeto `proto-tes` com o próprio login, na região `us-east-2`.
- CloudShell (ícone `>_`) para a verificação.

A fila não depende de VPC nem de security group: o SQS é um serviço regional acessado
pela API pública da AWS (a saída `0.0.0.0/0` dos SGs do app e do worker, report 13,
já cobre o acesso).

## 3. Decisões e configurações

| Configuração | `proto2-media-jobs` | `proto2-media-jobs-dlq` | Por quê |
|---|---|---|---|
| Tipo | **Standard** | **Standard** | FIFO garante ordem e entrega única, que o processamento não precisa, e tem vazão menor. A DLQ de uma fila standard tem de ser standard |
| Criptografia | **SSE-SQS** | **SSE-SQS** | Criptografia em repouso sem custo e sem permissão de KMS nas roles (ARQ §8.8); SSE-KMS cobraria cada chamada à chave |
| Visibility timeout | **1800 s (30 min)** | 30 s (padrão) | Ver "Visibilidade × heartbeat" abaixo. Ninguém consome a DLQ |
| Receive message wait time | **20 s** | 0 (padrão) | Long polling: sem mensagens, o `ReceiveMessage` espera até 20 s numa única chamada, em vez de voltar vazio na hora. Menos chamadas pagas e resposta imediata quando chega uma mensagem |
| Retenção | **4 dias** (padrão) | **14 dias** (máximo) | 4 dias cobrem com folga os workers parados (mínimo 0 no ASG). Na DLQ, 14 dias dão tempo de investigar a falha |
| Delivery delay | 0 | 0 | O job deve começar assim que possível |
| Tamanho máximo | 1024 KiB (padrão) | 1024 KiB (padrão) | A mensagem tem menos de 100 bytes |
| Dead-letter queue | **habilitada → DLQ, `maxReceiveCount = 3`** | desabilitada | Igual ao `MAX_RECEIVES = 3` do worker (ver "DLQ" abaixo) |
| Access policy | Basic: só o dono da fila | Basic: só o dono da fila | As permissões vêm das roles da aplicação e do worker (#81, ARQ §8.13), que dão só as ações necessárias e só nesta fila |
| Redrive allow policy | desabilitada | desabilitada | Sem restrição de quais filas podem usar a DLQ; só existe uma fila na conta que aponta para ela |
| Tags | `Project=proto2`, `Owner=Gabriel` | `Project=proto2`, `Owner=Gabriel` | Recursos novos da sprint 2 (ADR-019). O SQS já identifica a fila pelo nome, então não há tag `Name` |

### Por que uma fila e não um segundo load balancer (ADR-021)

O desenho inicial da equipe tinha "usuário → LB1 → app → mensageria → LB2 → servidores
de vídeo". Um load balancer distribui requisições HTTP **de entrada**: com um LB2, a API
teria de chamar os workers por HTTP e esperar, e um pico de uploads cairia direto neles.
Numa fila o sentido se inverte: os workers **buscam** as mensagens quando têm capacidade
(*pull*), e a própria fila distribui o trabalho e guarda o que ainda não foi processado.
Isso economiza um ALB (~US$ 12 no período), permite workers em zero quando não há vídeos
e dá uma métrica direta para escalar: o número de mensagens esperando
(`ApproximateNumberOfMessagesVisible`, #86).

### Visibilidade × heartbeat

Quando um worker recebe uma mensagem, ela não é apagada: fica **invisível** para os
outros workers durante o *visibility timeout*. Se o worker apagar a mensagem antes do
prazo, o job terminou. Se o worker morrer, o prazo vence e a mensagem reaparece para
outro worker.

O prazo precisa ser maior que o job mais longo; senão, um segundo worker pega o mesmo
vídeo no meio da transcodificação. Um vídeo de 10 min (o limite, ADR-023) pode levar
alguns minutos para virar três versões, então a fila usa **30 min**. Como garantia, o
worker tem um *heartbeat* (ARQ §5.10): a cada 10 min ele estende a visibilidade da
mensagem por mais 30 min (`ChangeMessageVisibility`) enquanto o job roda. O prazo nunca
vence durante um job vivo, e um worker que morreu libera a mensagem em no máximo 30 min.

No encerramento por `SIGTERM` (scale-in do ASG, deploy), o worker interrompe o FFmpeg e
devolve a mensagem com visibilidade **0**, para outro worker refazer o job na hora, em
vez de esperar 30 min.

### DLQ: o que acontece com uma mensagem que sempre falha

O SQS conta quantas vezes cada mensagem foi recebida (`ApproximateReceiveCount`). Com o
*redrive* `maxReceiveCount = 3`, quando a mensagem já foi recebida 3 vezes e não foi
apagada, a próxima tentativa de recebimento a **move para a DLQ** em vez de entregá-la.

O worker trata os dois tipos de falha de formas diferentes:

- **Falha permanente** (arquivo corrompido, vídeo acima de 10 min): o arquivo vira
  `failed` com o motivo e a mensagem é apagada. Tentar de novo não adiantaria.
- **Falha transitória** (S3, banco ou FFmpeg fora do ar): a mensagem não é apagada e
  volta após o visibility timeout. No **3º** recebimento com erro, o worker marca o
  arquivo como `failed` (`PROCESSING_ERROR`) para o usuário não ver "processando" para
  sempre, e deixa a mensagem na fila; o redrive a leva para a DLQ.

Mensagens na DLQ ficam 14 dias para análise e não são reprocessadas automaticamente
(reprocessar é item da lista de corte, ARQ §8.12).

### Entrega "pelo menos uma vez" e idempotência

A fila standard garante que toda mensagem é entregue **pelo menos uma vez**, mas, em
casos raros, pode entregar a mesma mensagem duas vezes, ou para dois workers. Somado ao
retorno após o visibility timeout, o worker precisa aceitar processar o mesmo arquivo
mais de uma vez sem estragar nada. O `processing_service` (#72) garante isso:

- o job começa com um `UPDATE ... WHERE status IN ('queued', 'processing')`: um arquivo
  já `ready`, `failed` ou excluído é ignorado (`skipped`) e a mensagem é apagada;
- as versões são gravadas em chaves fixas no S3 (`.../720p.mp4`, `.../thumb.jpg`): refazer
  o job sobrescreve os mesmos objetos, sem criar cópias;
- no banco, as versões e os metadados antigos são apagados antes de inserir os novos,
  numa transação com `SELECT ... FOR UPDATE`.

## 4. Passo a passo

As filas foram criadas pelo console (serviço **Amazon SQS**, console em inglês), em
2026-12-07, na ordem abaixo. A DLQ vem primeiro porque a fila principal aponta para o
ARN dela.

1. **Queues → Create queue**, para a DLQ:
   - *Type*: **Standard**; *Name*: `proto2-media-jobs-dlq`.
   - *Configuration*: *Message retention period* = **14 Days**; o resto no padrão.
   - *Encryption*: **Enabled**, *Encryption key type* = **Amazon SQS key (SSE-SQS)**.
   - *Access policy*: **Basic**, "Only the queue owner" para enviar e receber.
   - *Redrive allow policy* e *Dead-letter queue*: **Disabled**.
   - *Tags*: `Project` = `proto2`, `Owner` = `Gabriel`.
2. **Queues → Create queue**, para a fila principal:
   - *Type*: **Standard**; *Name*: `proto2-media-jobs`.
   - *Configuration*: *Visibility timeout* = **30 Minutes**; *Message retention period*
     = **4 Days**; *Delivery delay* = 0; *Maximum message size* no padrão;
     *Receive message wait time* = **20 Seconds**.
   - *Encryption*: **Enabled**, **SSE-SQS**.
   - *Access policy*: **Basic**, "Only the queue owner".
   - *Redrive allow policy*: **Disabled**.
   - *Dead-letter queue*: **Enabled**; *Queue* = ARN da `proto2-media-jobs-dlq`;
     *Maximum receives* = **3**.
   - *Tags*: `Project` = `proto2`, `Owner` = `Gabriel`.
3. Conferência na página de cada fila (painel *Details* e aba *Dead-letter queue*) e
   teste no CloudShell (seção 7).

![As duas filas criadas: Standard, com SSE-SQS](img/report_11_sqs_01_filas.png)

![Detalhes da proto2-media-jobs: retenção de 4 dias, visibilidade de 30 min, long polling de 20 s e DLQ habilitada](img/report_11_sqs_02_detalhes.png)

![Aba Dead-letter queue da proto2-media-jobs: proto2-media-jobs-dlq com Maximum receives 3](img/report_11_sqs_03_dlq.png)

## 5. Equivalente via AWS CLI

O script cria as mesmas filas numa conta limpa. Ele **não** foi usado para criar os
recursos deste report (criados pelo console) e para sem alterar nada se alguma das
filas já existir.

```bash
git clone <url-do-repositório> && cd <repositório>
export OWNER=<SeuNome>
bash infra/scripts/11_sqs.sh
```

| Bloco | O que faz |
|---|---|
| `00_env.sh` | Região, prefixo `proto2` (o script faz `export PROJECT=proto2`) e caminho do `infra/.state/outputs.env` |
| `lib.sh` | `require_env` (CLI, sessão e `OWNER`), `log`, `fail` e `save_output` |
| Proteção inicial | `get-queue-url` das duas filas: se alguma existir, para. O `create-queue` com o mesmo nome devolveria a fila existente (atributos iguais) ou falharia (atributos diferentes), e nenhum dos dois é o esperado numa conta limpa |
| 1/3 | `create-queue` da DLQ (retenção de 14 dias, SSE-SQS, tags) e `get-queue-attributes` do ARN |
| 2/3 | `create-queue` da fila principal com os atributos da seção 3. Os atributos vão num arquivo JSON temporário, porque o `RedrivePolicy` é um JSON dentro de uma string e quebra a sintaxe curta do CLI |
| 3/3 | `get-queue-attributes --attribute-names All` e `list-queue-tags` das duas filas |

As URLs e os ARNs ficam em `infra/.state/outputs.env` (fora do Git) como
`SQS_QUEUE_URL`, `SQS_QUEUE_ARN`, `SQS_DLQ_URL` e `SQS_DLQ_ARN`. `SQS_QUEUE_URL` é o
mesmo nome da variável que a API e o worker leem.

O script tem teste automatizado (`backend/tests/integration/test_sqs_script.py`, no CI):
ele roda o script com um `aws` falso e confere a ordem de criação, os atributos, as
tags, as saídas gravadas e a parada quando uma fila já existe.

Como as filas foram criadas pelo console, o `outputs.env` não foi gerado; os valores
estão na seção 6.

## 6. Recursos criados

| Recurso | Nome | URL / ARN | Tags |
|---|---|---|---|
| Fila SQS standard | `proto2-media-jobs` | `https://sqs.us-east-2.amazonaws.com/490711050705/proto2-media-jobs`<br>`arn:aws:sqs:us-east-2:490711050705:proto2-media-jobs` | `Project=proto2`, `Owner=Gabriel` |
| Fila SQS standard (DLQ) | `proto2-media-jobs-dlq` | `https://sqs.us-east-2.amazonaws.com/490711050705/proto2-media-jobs-dlq`<br>`arn:aws:sqs:us-east-2:490711050705:proto2-media-jobs-dlq` | `Project=proto2`, `Owner=Gabriel` |

Nenhum recurso existente foi modificado.

## 7. Verificação

Executado no CloudShell em 2026-12-07.

```bash
Q=$(aws sqs get-queue-url --queue-name proto2-media-jobs --query QueueUrl --output text)
D=$(aws sqs get-queue-url --queue-name proto2-media-jobs-dlq --query QueueUrl --output text)
```

**Atributos e tags da fila principal:**

```bash
aws sqs get-queue-attributes --queue-url "$Q" --output table --attribute-names \
  VisibilityTimeout ReceiveMessageWaitTimeSeconds MessageRetentionPeriod SqsManagedSseEnabled RedrivePolicy
aws sqs list-queue-tags --queue-url "$Q" --output table
```

```text
-----------------------------------------------------------------------------------------------------------------------------------------------
|                                                             GetQueueAttributes                                                              |
+---------------------------------------------------------------------------------------------------------------------------------------------+
||                                                                Attributes                                                                 ||
|+-------------------------------+-----------------------------------------------------------------------------------------------------------+|
||  MessageRetentionPeriod       |  345600                                                                                                   ||
||  ReceiveMessageWaitTimeSeconds|  20                                                                                                       ||
||  RedrivePolicy                |  {"deadLetterTargetArn":"arn:aws:sqs:us-east-2:490711050705:proto2-media-jobs-dlq","maxReceiveCount":3}   ||
||  SqsManagedSseEnabled         |  true                                                                                                     ||
||  VisibilityTimeout            |  1800                                                                                                     ||
|+-------------------------------+-----------------------------------------------------------------------------------------------------------+|
--------------------------
|      ListQueueTags     |
+------------------------+
||         Tags         ||
|+----------+-----------+|
||   Owner  |  Project  ||
|+----------+-----------+|
||  Gabriel |  proto2   ||
|+----------+-----------+|
```

**Atributos e tags da DLQ:**

```bash
aws sqs get-queue-attributes --queue-url "$D" --output table --attribute-names \
  MessageRetentionPeriod SqsManagedSseEnabled
aws sqs list-queue-tags --queue-url "$D" --output table
```

```text
------------------------------------------------------
|                 GetQueueAttributes                 |
+----------------------------------------------------+
||                    Attributes                    ||
|+-------------------------+------------------------+|
|| MessageRetentionPeriod  | SqsManagedSseEnabled   ||
|+-------------------------+------------------------+|
||  1209600                |  true                  ||
|+-------------------------+------------------------+|
--------------------------
|      ListQueueTags     |
+------------------------+
||         Tags         ||
|+----------+-----------+|
||   Owner  |  Project  ||
|+----------+-----------+|
||  Gabriel |  proto2   ||
|+----------+-----------+|
```

**Teste da DLQ** (critério da issue): enviar uma mensagem e recebê-la sem apagar, como
um worker que falha. `--visibility-timeout 0` faz a mensagem voltar na hora, em vez de
esperar 30 min.

```bash
aws sqs send-message --queue-url "$Q" --message-body '{"file_id":"teste-dlq"}' --query MessageId --output text
for i in 1 2 3 4; do
  printf 'Recebimento %s -> ApproximateReceiveCount = ' "$i"
  aws sqs receive-message --queue-url "$Q" --visibility-timeout 0 --wait-time-seconds 2 \
    --attribute-names ApproximateReceiveCount \
    --query 'Messages[0].Attributes.ApproximateReceiveCount' --output text
done
```

```text
7afb9e74-f22d-4019-81fb-3064840745d3
Recebimento 1 -> ApproximateReceiveCount = 1
Recebimento 2 -> ApproximateReceiveCount = 2
Recebimento 3 -> ApproximateReceiveCount = 3
Recebimento 4 -> ApproximateReceiveCount = None
```

Na 4ª tentativa a mensagem já tinha sido recebida 3 vezes (`maxReceiveCount`), e o SQS
a moveu para a DLQ em vez de entregá-la (`None` = nenhuma mensagem).

**Contadores e mensagem na DLQ:**

```bash
aws sqs get-queue-attributes --queue-url "$Q" --attribute-names ApproximateNumberOfMessages \
  --query Attributes.ApproximateNumberOfMessages --output text
aws sqs get-queue-attributes --queue-url "$D" --attribute-names ApproximateNumberOfMessages \
  --query Attributes.ApproximateNumberOfMessages --output text
aws sqs receive-message --queue-url "$D" --visibility-timeout 0 --wait-time-seconds 5 \
  --query 'Messages[0].[MessageId,Body]' --output text
```

```text
0
1
7afb9e74-f22d-4019-81fb-3064840745d3    {"file_id":"teste-dlq"}
```

A fila principal ficou vazia e a DLQ com 1 mensagem, com o **mesmo `MessageId`** da
enviada: é a própria mensagem, movida pelo redrive. (O contador da DLQ ainda mostrava 0
logo após o teste; ver seção 10.)

![Teste da DLQ no CloudShell: recebimentos 1, 2, 3 e None; a mensagem aparece na DLQ](img/report_11_sqs_04_teste_dlq.png)

Depois do print, a mensagem de teste foi removida com
`aws sqs purge-queue --queue-url "$D"`.

## 8. Como conectar / integrar

| Quem | Como usa a fila | Onde |
|---|---|---|
| API (`proto2-app-role`) | `QueueService.publish` no `complete` de vídeo e áudio: `sqs:SendMessage`; `sqs:GetQueueAttributes` | #71, ARQ §5.10 e §8.13 |
| Worker (`proto2-worker-role`) | long polling de 20 s, `ChangeMessageVisibility` no heartbeat e no `SIGTERM`, `DeleteMessage` ao terminar: `sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:ChangeMessageVisibility`, `sqs:GetQueueAttributes` | #72, ARQ §5.10 e §8.13 |
| Configuração | `QUEUE_BACKEND=sqs` e `SQS_QUEUE_URL=https://sqs.us-east-2.amazonaws.com/490711050705/proto2-media-jobs` no Parameter Store (`/proto2/prod/`) | #81, ARQ §8.14 |
| Roles de IAM | o ARN da fila substitui `arn:aws:sqs:REGION:ACCOUNT_ID:proto2-media-jobs` nas policies | #81, ARQ §8.13 |
| Auto Scaling dos workers | alarmes em `ApproximateNumberOfMessagesVisible` (scale-out) e em visíveis + `ApproximateNumberOfMessagesNotVisible` = 0 por 10 min (scale-in) | #86, ARQ §8.18 |
| Dev local | ElasticMQ no `docker-compose.yml`, com as mesmas filas e atributos (`infra/dev/elasticmq.conf`) | #71, `backend/README.md` |

As roles não precisam de permissão de KMS: com SSE-SQS a chave é gerenciada pelo próprio
SQS. Nenhuma role precisa de acesso à DLQ: a movimentação para ela é feita pelo SQS.

Para inspecionar a DLQ: console → `proto2-media-jobs-dlq` → **Send and receive messages**
→ **Poll for messages**. O corpo traz o `file_id` do arquivo que falhou; o motivo fica
no log do worker (grupo `/proto2/worker` do CloudWatch Logs, ARQ §8.19).

## 9. Custos

| Item | Preço | Uso estimado na sprint | Custo |
|---|---|---|---|
| Requisições SQS standard | 1 milhão por mês grátis; depois US$ 0,40 por milhão | Um worker ligado o mês inteiro faz ~130 mil `ReceiveMessage` (1 a cada 20 s); com o ASG em 0 a maior parte do tempo, bem menos. Cada vídeo soma poucas chamadas (envio, heartbeat, exclusão) | US$ 0 |
| Filas, retenção e criptografia SSE-SQS | sem custo próprio | 2 filas | US$ 0 |
| Métricas do SQS no CloudWatch | métricas básicas gratuitas | usadas pelos alarmes do #86 (os alarmes são contados no report 17) | US$ 0 |

O long polling é o que mantém o custo em zero: sem ele, um worker ocioso faria várias
chamadas vazias por segundo. Estimativa geral da sprint no report 09.

## 10. Problemas encontrados e soluções

| Problema | Solução |
|---|---|
| No teste da DLQ, o contador `ApproximateNumberOfMessages` da DLQ ainda mostrava **0** 30 s depois do 4º recebimento, embora a fila principal já estivesse em 0 | Não era falha do redrive: os contadores `Approximate*` do SQS são eventualmente consistentes e podem levar mais de 1 minuto para atualizar. Rodado de novo pouco depois, mostrou **1**, e o `receive-message` na DLQ (que não depende do contador) trouxe a mensagem com o mesmo `MessageId` (seção 7) |

## 11. Como desfazer

Ordem (o report 08 consolida o teardown dos dois protótipos):

1. Apagar antes quem usa a fila (ASGs do app e dos workers, reports 16 e 17), para nada
   publicar ou consumir mensagens no meio da exclusão.
2. Apagar a fila principal primeiro (ela referencia a DLQ no redrive) e depois a DLQ:

   ```bash
   aws sqs delete-queue --queue-url "$(aws sqs get-queue-url --queue-name proto2-media-jobs --query QueueUrl --output text)"
   aws sqs delete-queue --queue-url "$(aws sqs get-queue-url --queue-name proto2-media-jobs-dlq --query QueueUrl --output text)"
   ```

Depois de apagada, uma fila leva até 60 s para sumir, e o mesmo nome só pode ser criado
de novo depois disso. Para recriar, rode o `11_sqs.sh` (seção 5).

Para só esvaziar uma fila, sem apagá-la: `aws sqs purge-queue --queue-url <url>` (vale
em até 60 s).

## 12. Referências

- [Filas standard do Amazon SQS](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues.html)
- [Visibility timeout](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-visibility-timeout.html)
- [Short polling e long polling](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-short-and-long-polling.html)
- [Dead-letter queues](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html)
- [Criptografia em repouso (SSE)](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-server-side-encryption.html)
- [Preços do Amazon SQS](https://aws.amazon.com/sqs/pricing/)
- [AWS CLI — `aws sqs`](https://docs.aws.amazon.com/cli/latest/reference/sqs/)
- ARQUITETURA.md: §5.10 (fila e worker), §8.12 (fila), §8.13 (roles), §8.18 (Auto Scaling dos workers) e ADR-021
