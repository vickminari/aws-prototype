# Report 19 — Health check tolerante e escala por requisições no ASG do app

| Campo | Valor |
|---|---|
| Responsável | José Victor |
| Issue | #130 (depende da #129) |
| Data | 2026-12-09 |
| Projeto (AWS Settings) | `proto-tes` |
| Região | `us-east-2` (Ohio) |
| Como foi feito | Script `infra/scripts/19_app_resiliencia.sh` (seção 4) |
| Script relacionado | `infra/scripts/19_app_resiliencia.sh` (usa `00_env.sh` e `lib.sh`, com `PROJECT=proto2`) |

> **Resultado:** em 2026-12-09 o `proto2-tg-app` passou a tolerar 75 s sem resposta antes de marcar a instância como doente (antes, 45 s), e o `proto2-asg-app` ganhou a política `proto2-app-req`, que escala por requisições por instância, além das de CPU e memória. Os 2 processos do Uvicorn (`WEB_CONCURRENCY=2`) e a correção do deadlock (#129) entraram em produção no deploy da `main` `0003643c` (seção 4.1), com **280 de 280** respostas HTTP 200 durante a troca.

## 1. Objetivo

Na rampa até 300 usuários da #88 (2026-12-09, 08:51–09:09 de Brasília), o app ficou fora do ar e o ASG trocou a instância três vezes, sem nunca acrescentar outra:

```
11:51:16  Terminating i-04026f6d4724cab39  (ELB system health check failure)
11:51:17  Launching   i-00bb9f46f1a3ea700  (unhealthy instance needing to be replaced)
11:57:18  Terminating i-00bb9f46f1a3ea700  (ELB system health check failure)
11:57:20  Launching   i-083eacfb416195374  (unhealthy instance needing to be replaced)
12:03:12  Terminating i-083eacfb416195374  (ELB system health check failure)
12:03:14  Launching   i-0c52e161a5753cc04  (unhealthy instance needing to be replaced)
```

A causa principal foi um deadlock entre o threadpool da API e o pool do banco, corrigido na #129 (ADR-038). Ele também expôs dois pontos fracos da infraestrutura:

- **A escala dependia só de CPU e memória.** Com a API travada, a CPU ficou entre 4% e 15% (pico de 66% por um minuto) e a memória em 35%: nenhuma política disparou.
- **O health check desistia rápido.** Com 3 falhas de 5 s, a instância saía do grupo em 45 s, e a substituta recebia a mesma carga sozinha.

Este report resolve os dois e passa a API a usar as 2 vCPUs da `t3.small`.

## 2. Pré-requisitos

- `proto2-tg-app` ligado ao `proto2-alb` (report 14).
- `proto2-asg-app` com as políticas `proto2-app-cpu-80` e `proto2-app-mem-80` (report 16).
- Para os 2 processos da API: a correção da #129 e o deploy da `main` (report 18).

## 3. Decisões e configurações

### Health check (`proto2-tg-app`)

| Item | Antes (report 14) | Depois |
|---|---|---|
| Caminho | `/api/health/live` | igual |
| Intervalo | 15 s | igual |
| Timeout | 5 s | **10 s** (precisa ser menor que o intervalo) |
| Sucessos para entrar | 2 | igual |
| Falhas para sair | 3 (45 s) | **5 (75 s)** |

Mais folga só ajuda se a instância voltar a responder. Por isso a mudança depende da #129: sem o deadlock, uma instância sobrecarregada fica lenta, mas responde ao health check, que agora roda no event loop.

### Política `proto2-app-req`

| Item | Valor |
|---|---|
| Tipo | target tracking |
| Métrica | `ALBRequestCountPerTarget` (`ResourceLabel` = `app/proto2-alb/aa5a51fb3028d613/targetgroup/proto2-tg-app/4501e6a66fc351c1`) |
| Alvo | **1.200 requisições por minuto por instância** (`REQUESTS_PER_INSTANCE`) |

O alvo vem da #88: 20 usuários geraram 1.678 requisições em 5 min (~340/min), com a CPU em ~10%. Com 1.200/min (~20 req/s, uns 70 usuários no mesmo padrão), o grupo cresce bem antes do limite de uma instância. As requisições do health check do ALB não entram na métrica.

Com três políticas, o grupo cresce se **qualquer uma** pedir e só encolhe quando **as três** permitem. Sem tráfego, o ALB não publica a métrica e os alarmes ficam em `INSUFFICIENT_DATA`. Isso é normal; a ação agendada da madrugada (ADR-032) leva o grupo de volta a 0 de qualquer forma.

### 2 processos do Uvicorn

`WEB_CONCURRENCY: "2"` no serviço `api` do `docker-compose.app.yml`. O Uvicorn lê essa variável quando não recebe `--workers`, então o `entrypoint.sh` não muda e o compose de dev (com `--reload`) continua com um processo. As migrações rodam uma vez, no `entrypoint.sh`, antes do Uvicorn.

Orçamento de conexões no `db.t4g.micro` (~80): cada processo tem o seu pool de 3 + 2. Com 3 instâncias × 2 processos × 5 = 30, mais 3 workers × 5 = 15, são **45 conexões** no pior caso.

## 4. Passo a passo

No CloudShell, na raiz do repositório:

```bash
export OWNER=SeuNome
bash infra/scripts/19_app_resiliencia.sh
# opcional: REQUESTS_PER_INSTANCE=900 bash infra/scripts/19_app_resiliencia.sh
```

Saída da execução de 2026-12-09:

```
==> 0/3 Localizando proto2-tg-app, o ALB dele e proto2-asg-app
Região: us-east-2 · Owner: Victor · ResourceLabel: app/proto2-alb/aa5a51fb3028d613/targetgroup/proto2-tg-app/4501e6a66fc351c1

==> 1/3 Health check do proto2-tg-app: timeout 10 s, 5 falhas

==> 2/3 Política proto2-app-req (1200 requisições/min por instância)

==> 3/3 Verificação
-------------------------------------
|       DescribeTargetGroups        |
+--------------+--------------------+
|  HealthCheck |  /api/health/live  |
|  Intervalo   |  15                |
|  NaoSaudavel |  5                 |
|  Nome        |  proto2-tg-app     |
|  Saudavel    |  2                 |
|  Timeout     |  10                |
+--------------+--------------------+
------------------------------------------------------------------------
|                           DescribePolicies                           |
+---------+---------+----------------------------+---------------------+
| Alarmes |  Alvo   |          Metrica           |      Politica       |
+---------+---------+----------------------------+---------------------+
|  2      |  80.0   |  ASGAverageCPUUtilization  |  proto2-app-cpu-80  |
|  2      |  80.0   |  mem_used_percent          |  proto2-app-mem-80  |
|  2      |  1200.0 |  ALBRequestCountPerTarget  |  proto2-app-req     |
+---------+---------+----------------------------+---------------------+
```

### 4.1 Deploy da `main` com a #129 e a #130

Em 2026-12-09, depois do merge do PR #135 (`dev → main`), pelo `18_deploy.sh` (report 18) com `IMAGE_TAG=0003643c7fc0b4b737c98c39a6229be98eb35538`:

```
==> 3/4 Acompanhando o refresh (até 30 min; ...)
    13:27:26  proto2-asg-app: Pending None%
    13:27:28  proto2-asg-worker: Pending None%
    13:27:45  proto2-asg-app: InProgress 25%
    13:27:47  proto2-asg-worker: InProgress 25%
    13:32:42  proto2-asg-app: InProgress 50%
    13:33:02  proto2-asg-app: InProgress 100%
    13:33:04  proto2-asg-worker: InProgress 100%
    13:33:43  proto2-asg-worker: Successful 100%
    13:34:01  proto2-asg-app: Successful 100%
    Disponibilidade durante o refresh: 280 de 280 respostas com HTTP 200

==> 4/4 Verificação
https://d650hdzjflpz8.cloudfront.net/api/health → HTTP 200 {"status":"ok","db":"ok"}
|  InService |  i-06fdcacfdc14fec8b  |  Healthy |
==> Pronto. /proto2/prod/IMAGE_TAG = 0003643c7fc0b4b737c98c39a6229be98eb35538
```

Processos do container `api` na instância nova (Run Command `AWS-RunShellScript` com `docker top`): o Uvicorn pai e **dois processos de trabalho**; o log `/proto2/app` (stream `api/i-06fdcacfdc14fec8b`) mostra `Started server process [9]` e `[10]`.

```
PID    PPID   COMMAND
29047  29022  /opt/venv/bin/python /opt/venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
29084  29047  /opt/venv/bin/python -B -c from multiprocessing.resource_tracker import main;...
29085  29047  /opt/venv/bin/python -B -c from multiprocessing.spawn import spawn_main; ...
29086  29047  /opt/venv/bin/python -B -c from multiprocessing.spawn import spawn_main; ...
```

`docker exec ... env` → `WEB_CONCURRENCY=2`; imagem `ghcr.io/vickminari/aws-prototype-api:0003643c7fc0b4b737c98c39a6229be98eb35538`.

## 5. Recursos criados ou modificados

| Recurso | Situação | Mudança |
|---|---|---|
| `proto2-tg-app` | modificado (já era da sprint 2; tags iguais) | timeout 10 s, 5 falhas |
| `proto2-app-req` (política do `proto2-asg-app`) | novo | target tracking em `ALBRequestCountPerTarget` = 1.200 |
| `TargetTracking-proto2-asg-app-AlarmHigh-…` / `AlarmLow-…` | novos, criados pelo Auto Scaling | alarmes da `proto2-app-req` (limiares 1.200 e 1.080) |

## 6. Verificação

- [x] Testes do script com `aws` falso: `backend/tests/integration/test_app_resiliencia_script.py`.
- [x] Execução na AWS (seção 4) e instância `healthy` no `proto2-tg-app` logo depois, com `/api/health` → 200 pela CloudFront.
- [x] Depois do deploy da `main`: dois processos de trabalho do Uvicorn na instância (seção 4.1).
- [ ] Reteste da rampa da #88: o ASG acrescenta instâncias (`Launching ... in response to ... proto2-app-req`) em vez de trocar a única.

### Problema encontrado: scripts pelo Git Bash no Windows

Os scripts foram feitos para o CloudShell. Pelo Git Bash, o `aws.exe` e o `curl` do Windows não entendem os caminhos do MSYS: `MSYS_NO_PATHCONV=1` protege os nomes da Parameter Store (`/proto2/...`), mas quebra o `curl -o /dev/null` dos scripts (`curl: (23) Failure writing output`), e o `aws.exe` não lê arquivos em `/tmp`. Funcionou com `MSYS2_ARG_CONV_EXCL="/proto2;/api/"` (só esses caminhos ficam sem conversão) e `TMPDIR` num caminho `C:/...`. No CloudShell nada disso é necessário.

## 7. Custos

Sem custo fixo novo: os dois alarmes do target tracking ficam na cota gratuita do CloudWatch (10 alarmes). As instâncias extras só existem durante a carga (t3.small, ~US$ 0,02/h cada).

## 8. Como desfazer

```bash
aws autoscaling delete-policy --auto-scaling-group-name proto2-asg-app --policy-name proto2-app-req
aws elbv2 modify-target-group --target-group-arn <arn do proto2-tg-app> \
  --health-check-timeout-seconds 5 --unhealthy-threshold-count 3
```

E, para voltar a um processo da API, remover o `WEB_CONCURRENCY` do `docker-compose.app.yml` e fazer o deploy.

## 9. Referências

- [Target tracking com `ALBRequestCountPerTarget`](https://docs.aws.amazon.com/autoscaling/ec2/userguide/as-scaling-target-tracking.html)
- [Health checks de target groups](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)
- [Uvicorn: `--workers` e `WEB_CONCURRENCY`](https://www.uvicorn.org/settings/#production)
