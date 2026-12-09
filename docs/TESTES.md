# Estratégia de testes e validação

Este documento descreve como validar o protótipo e relaciona os requisitos aos
testes automatizados e manuais. A matriz detalhada de rastreabilidade está em
[REQUISITOS.md](REQUISITOS.md#11-matriz-de-rastreabilidade); esta tabela
complementa-a com os principais arquivos de teste.

## Estratégia por camada

| Camada | O que verifica | Onde |
|---|---|---|
| Unitário (U) | Regras isoladas de autenticação, cotas, tipos de mídia, storage, processamento de imagem/áudio/vídeo, fila e worker. | `backend/tests/unit/` |
| Integração (I) | API FastAPI com `TestClient`, banco SQLite em memória e dependências de storage/fila substituídas ou locais. Inclui cadastro, sessão/CSRF, upload, processamento, listagem, edição e exclusão. | `backend/tests/integration/` |
| Frontend (C) | Componentes, páginas, rotas e serviços React com Vitest e Testing Library. | `frontend/src/**/*.test.*` |
| Carga (L) | Latência e escalabilidade da API e dos grupos de Auto Scaling, com evidências do Locust/CloudWatch. Executar somente no ambiente de teste autorizado. | `backend/tests/load/` (issue #88); resultados na seção [Teste de carga](#teste-de-carga-issue-88). |
| Manual em produção (M) | Fluxos reais de navegador, segurança de acesso, limites, reprodução de mídia e evidências. | Seção da Sprint 2 em [checklist_validacao.md](checklist_validacao.md), a completar. |

Os testes automatizados usam dados e arquivos gerados durante a execução; não
dependem de credenciais AWS nem de arquivos de mídia commitados. O teste de
integração de ciclo completo usa o storage local em diretório temporário, sem
acessar S3 ou a produção.

## Como executar

### Backend

Na pasta `backend`:

```bash
uv sync --locked --extra dev
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync pytest --cov=app --cov-report=term-missing --cov-fail-under=70
```

Para executar somente o teste de ciclo completo:

```bash
uv run --no-sync pytest -q tests/integration/test_full_media_flow.py
```

Os testes usam SQLite em memória. A CI instala FFmpeg para executar os testes que
o utilizam; sem FFmpeg, os casos marcados podem ser pulados localmente.

### Frontend

Na pasta `frontend`:

```bash
npm ci
npm run lint
npm run format:check
npm run test -- --run
npm run build
```

O comando de testes é executado em modo único, sem watcher. A configuração atual
não gera um percentual de cobertura do frontend.

### Carga

Os scripts, os parâmetros e a forma de ler o resultado estão em
[backend/tests/load/README.md](../backend/tests/load/README.md). Resumo, a partir
da pasta `backend` e com a senha dos usuários de teste em `LOAD_PASSWORD`:

```bash
uv run --no-project --python 3.12 --with locust python tests/load/preparar_usuarios.py \
  --host "$HOST" --usuarios 20 --arquivos 50
uv run --no-project --python 3.12 --with locust locust -f tests/load/locustfile.py --host "$HOST" \
  --headless -u 20 -r 2 -t 5m --html relatorio_20.html --csv r20
```

Rodar a partir do CloudShell em `us-east-2`, para que a latência medida seja a
do sistema e não a da distância até Ohio. Avisar a equipe antes de cada rodada,
porque a rampa de 300 usuários satura o app por alguns minutos.

### Validação manual

Executar o checklist da Sprint 2 em `checklist_validacao.md` no ambiente de
produção autorizado e preencher, para cada cenário, o passo, o resultado
esperado, o resultado obtido e a referência ao print. A seção existente no
arquivo documenta a issue #24; ela não substitui a nova seção da Sprint 2.
Registrar falhas como issues com os rótulos `bug` e `bloqueante`.

## Cobertura e última execução

Medição local em **09/12/2026**:

| Suíte | Resultado | Cobertura |
|---|---:|---:|
| Backend (unitários e integração) | 687 testes passaram | **96%** do pacote `app` (2.493 linhas executáveis; 92 não cobertas) |
| Frontend | 107 testes passaram em 17 arquivos | Percentual não configurado |

A medição de 96% foi obtida com a suíte abaixo, que exclui os testes de scripts
de infraestrutura e de inicialização/FFmpeg do worker. Portanto, é uma medição
da seleção indicada, não substitui a execução completa da CI:

```bash
uv run --no-sync pytest tests/unit tests/integration --cov=app --cov-report=term-missing \
  --ignore=tests/integration/test_asg_app_script.py \
  --ignore=tests/integration/test_cloudfront_script.py \
  --ignore=tests/integration/test_deploy_script.py \
  --ignore=tests/integration/test_sqs_script.py \
  --ignore=tests/unit/test_worker_entrypoint.py \
  --ignore=tests/unit/test_worker_ffmpeg.py
```

A cobertura mínima exigida para o backend na CI é 70%. Para atualizar os
números deste quadro, executar os comandos completos das seções Backend e
Frontend e registrar a data e os resultados.

## Matriz complementar RF/RNF → testes

Os IDs e critérios completos permanecem na [matriz de rastreabilidade dos
requisitos](REQUISITOS.md#11-matriz-de-rastreabilidade).

| Requisito | Testes automatizados principais | Validação manual |
|---|---|---|
| RF-1.1 | `backend/tests/integration/test_register.py`; `frontend/src/pages/RegisterPage.test.tsx` | Cadastro pela CloudFront |
| RF-1.2 | `test_login.py`, `test_current_user.py`, `test_csrf_http.py`, `test_logout.py` | Login, cookie, CSRF e logout |
| RF-1.3 | `test_user_endpoints.py`, `test_avatar_endpoints.py`; testes de perfil/senha no frontend | Edição de perfil e imagem |
| RF-2.1, RF-2.6 | `test_upload_endpoints.py`, `test_local_storage_upload.py`, `backend/tests/unit/test_image_processing.py`; `UploadPanel.test.tsx` | Todos os formatos, tipo falso, SVG e cota |
| RF-2.2 | `backend/tests/unit/test_storage_s3.py`, `test_local_media.py` | URL direta do S3 deve retornar `AccessDenied` |
| RF-2.3, RF-5.1, RF-5.2 | `test_file_detail.py`; `frontend/src/pages/FileViewPage.test.tsx` | Visualização de imagem, áudio e vídeo |
| RF-2.4 | `test_file_update.py`; `frontend/src/pages/DrivePage.test.tsx` | Persistência de nome, descrição e tags |
| RF-2.5 | `test_file_delete.py`; `frontend/src/pages/DrivePage.test.tsx` | Exclusão e cota devolvida |
| RF-2.7, RF-3.1, RF-3.2, RF-4.1–RF-4.3 | `test_file_listing.py`; `frontend/src/pages/DrivePage.test.tsx` | Busca, filtros combinados e estado vazio |
| RF-2.8–RF-2.10 | `backend/tests/unit/test_video_processing.py`, `test_video_rules.py` | Vídeo processado e versões reproduzíveis |
| RF-2.11 | `test_file_detail.py`; `frontend/src/components/file/VideoPlayer.test.tsx` | Troca de qualidade mantendo a posição |
| RF-2.12 | `backend/tests/unit/test_audio_processing.py`; `frontend/src/pages/FileViewPage.test.tsx` | Reprodução e propriedades do áudio |
| RNF-01, RNF-02 | `backend/tests/load/locustfile.py` (Locust, issue #88) | 20 usuários na produção: p95 de 90 ms e 49 ms ([resultados](#teste-de-carga-issue-88)) |
| RNF-03 | `test_upload_endpoints.py`, `test_full_media_flow.py` | Tempo de processamento da imagem |
| RNF-04 | Testes unitários de vídeo | Tempo de processamento do vídeo real |
| RNF-05, RNF-06 | Rampa do Locust (issue #88) | Histórico dos ASGs e alarmes ([resultados](#teste-de-carga-issue-88); reports 16, 17 e 19) |
| RNF-07 | `test_file_detail.py`, `test_file_update.py`, `test_file_delete.py` | Arquivo de outro usuário deve retornar 404 |
| RNF-08 | `test_storage_s3.py`, `test_local_media.py` | Acesso S3 sem assinatura e HTTPS |
| RNF-09 | Testes de páginas/componentes frontend | Layout responsivo de 360 px a 1440 px |
| RNF-10 | `test_upload_endpoints.py`, `backend/tests/unit/test_quota_service.py` | Limite de 99 MB usados + arquivo de 2 MB |

## Fluxo completo de integração

`backend/tests/integration/test_full_media_flow.py` valida, na mesma execução:

1. registrar um usuário e autenticar por login;
2. iniciar um upload de imagem e enviar o arquivo pelo endpoint do storage local;
3. concluir o upload e verificar que a mídia fica pronta;
4. listar e pesquisar o arquivo;
5. editar nome, descrição e tags;
6. excluir o arquivo e confirmar que a listagem fica vazia e a cota é devolvida.

## Teste de carga (issue #88)

Executado em **09/12/2026** contra a produção (`https://d650hdzjflpz8.cloudfront.net`),
a partir do CloudShell em `us-east-2`, com o Locust 2.48. Horários em BRT.

### Preparação e cenário

- 20 usuários de teste (`carga01` a `carga20`), cada um com 50 imagens pequenas
  enviadas pelo fluxo real de upload: 1.000 uploads em 5 min 10 s, sem erro.
- Cada usuário simulado faz login (CSRF + cookie) e repete, com pausa de 1 a 3 s:
  listar 50 itens (peso 5), pesquisar por nome (2), filtrar por tipo (1), abrir um
  detalhe (2) e iniciar um upload, excluindo em seguida o arquivo criado (1), para
  não consumir a cota. Nenhum vídeo é baixado, para não gerar tráfego de saída.

### RNF-01 e RNF-02: 20 usuários simultâneos (5 min)

Versão no ar: `832e7ea` (`main`). 1.678 requisições, **0 falhas**.

| Rota | p50 | p95 | p99 | Máx. | Meta | Resultado |
|---|---:|---:|---:|---:|---|---|
| `GET /api/files?page_size=50` | 52 ms | **90 ms** | 170 ms | 380 ms | p95 < 1 s (RNF-01) | ✅ Atendido |
| `POST /api/files/uploads` | 20 ms | **49 ms** | 80 ms | 160 ms | p95 < 300 ms (RNF-02) | ✅ Atendido |
| `GET /api/files/{id}` | 22 ms | 61 ms | 130 ms | 170 ms | — | — |
| `GET /api/files?q=...` | 27 ms | 66 ms | 120 ms | 186 ms | — | — |
| `GET /api/files?type=...` | 15 ms | 59 ms | 110 ms | 350 ms | — | — |
| `DELETE /api/files/{id}` | 96 ms | 140 ms | 160 ms | 220 ms | — | — |
| `POST /api/auth/login` | 310 ms | 349 ms | 349 ms | 349 ms | — | Lento de propósito (hash da senha) |

### RNF-05: rampa até 300 usuários, antes e depois da correção

Os dois testes usaram os mesmos parâmetros: 1 usuário novo por segundo até 300,
15 minutos no total. A rampa existe para saturar uma instância e forçar a escala.

![Rampa antes e depois da correção: usuários ativos, requisições atendidas por segundo e falhas por segundo nos 15 minutos de cada teste](aws/img/report_88/rampa_antes_depois.png)

| | Rampa 1 (antes) | Rampa 2 (depois) |
|---|---|---|
| Início | 08:48:50 | 10:48:59 |
| Versão no ar | `832e7ea` | `0003643` (com #132 e #133) |
| Requisições | 25.060 | 49.488 |
| Falhas | **22.413 (89,4%)**: 20.309 × 502, 1.287 × 503, 817 × 504 | **0** |
| O que o ASG fez | **Substituiu** a única instância 3 vezes por falha no health check (08:51, 08:57, 09:03) | **Acrescentou** instâncias: 1 → 2 (alarme de CPU) → 3 (alarme de requisições) |
| Vazão atendida | Caiu a quase zero a cada substituição | ~37 req/s com 1 instância, ~75 com 2, ~115 com 3 |
| Disponibilidade | App fora do ar ou instável de 08:51 a 09:09 | No ar o tempo todo |
| Fim da carga | Voltou sozinho às 09:09, já sem carga | Scale-in automático: 3 → 2 às 11:21 e 2 → 1 às 11:23 |

**Linha do tempo da rampa 2**

| Horário | Usuários | Req/s | Instâncias | Evento |
|---|---:|---:|---:|---|
| 10:48:59 | 0 | — | 1 | Início |
| 10:53–10:57 | 240–300 | ~37 | 1 | Instância saturada: as requisições esperam na fila (p95 até 7,5 s), mas nenhuma falha |
| 10:54:43 | 300 | ~37 | 1 → 2 | Alarme `proto2-app-cpu-80` → ASG lança a 2ª instância (10:54:51) |
| 10:58 | 300 | **72** | 2 | A 2ª instância passa a atender: a vazão dobra |
| 11:00:01 | 300 | ~76 | 2 → 3 | Alarme `proto2-app-req` → ASG lança a 3ª instância (11:00:02) |
| 11:03 | 300 | **115** | 3 | A 3ª instância passa a atender |
| 11:03:59 | — | — | 3 | Fim da carga |
| 11:21–11:23 | 0 | — | 3 → 2 → 1 | Scale-in pelos alarmes de baixa |

**Causa da falha da rampa 1.** As rotas síncronas do FastAPI rodam num grupo de
~40 threads, e o pool de conexões do banco tinha 3 + 2 conexões, com espera de
até 30 s por conexão. Sob a rampa, as threads ficavam todas presas esperando o
banco. O `GET /api/health/live` também era síncrono, então entrava na mesma
fila, estourava o timeout do target group e a instância era marcada como doente.
O ASG então a substituía antes de o alarme de CPU (3 min) conseguir acrescentar
instâncias, e a substituta recebia a carga sozinha e caía de novo. A
configuração seguia o planejado (ADR-027, ASG com mínimo 1); o efeito, porém,
era o que o ADR-027 queria evitar: o health check dependia do banco de forma
indireta.

**Correção.** Feita entre as duas rodadas, com deploy da `main` (`0003643`):

- #132 (ADR-038): `health_live` passou a `async def`, fora do threadpool; o
  `get_db` espera uma vaga no event loop; a espera por conexão caiu para 10 s e,
  passado esse tempo, a API responde 503 em vez de travar.
- #133 (ADR-039, report 19): health check do target group mais tolerante,
  política de escala por requisições por instância e 2 processos da API por
  instância.

**Resultado do RNF-05: ✅ atendido depois da correção.** O alarme de CPU disparou
com a instância saturada, e a nova instância passou a atender cerca de 3 min
depois de lançada (vazão de 37 para 72 req/s às 10:58), dentro dos 5 min. O
histórico do ASG marca o fim da atividade de lançamento 5 min 5 s depois do
início nas três instâncias do dia, porque inclui o warm-up configurado de 300 s,
e não o momento em que a instância começa a atender.

O p95 de 7 s com 300 usuários não contradiz o RNF-01, que é medido com 20
usuários. A rampa mede a escala, e cada usuário novo começa com um login, que é
a operação mais pesada.

### RNF-06: escala dos workers

Não foi repetido neste teste: no dia da apresentação o ASG dos workers estava
com mínimo 1. O comportamento já está medido no
[report 17](aws/report_17_asg_worker.md):

- **0 → 1:** 3 min 45 s do envio da mensagem ao worker recebê-la (< 5 min). ✅
- **1 → 0:** a fila esvaziou às 01:29:54 (UTC) e o alarme
  `proto2-worker-backlog-empty` reduziu a capacidade para 0 às 01:41:26, depois
  dos 10 períodos de 1 min com fila vazia; o worker encerrou com `SIGTERM` em
  17 s. ✅

Essa medição usou uma mensagem enviada manualmente à fila (o job falhou porque
o banco ainda não tinha as tabelas da sprint 2), e não um upload de vídeo. Para
o RNF-06 isso não muda o resultado: os alarmes de escala olham só a quantidade
de mensagens na fila, não o conteúdo. O processamento de um vídeo real está
medido no RNF-04 (vídeo 1080p em 1 min 3 s, também no report 17).

### Melhorias propostas

- Mínimo de 2 instâncias do app, uma em cada AZ, para que uma segure o tráfego
  enquanto a escala age (dobra o custo do app).
- Repetir a rampa com subida mais lenta, para medir em que ponto a escala entra
  antes de as respostas passarem de 1 s.

Os relatórios HTML do Locust (`relatorio_20.html`, `relatorio_rampa.html`,
`relatorio_rampa2.html`, ~1 MB cada) ficam com o responsável pela issue e não
são versionados.
