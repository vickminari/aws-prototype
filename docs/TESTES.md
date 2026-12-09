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
| Carga (L) | Latência e escalabilidade da API e dos grupos de Auto Scaling, com evidências do Locust/CloudWatch. Executar somente no ambiente de teste autorizado. | Planejado na issue #88; a pasta `backend/tests/load/` ainda não existe nesta branch. |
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

Quando o script da issue #88 estiver disponível, executar a partir da pasta
`backend`, contra o ambiente de carga autorizado:

```bash
locust -f tests/load/locustfile.py --host "$BASE_URL"
```

O cenário e os limites de usuários devem seguir a issue #88 e os RNFs
correspondentes; não executar carga contra produção sem autorização. Guardar o
relatório do Locust e as evidências do CloudWatch junto ao registro da
validação.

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
| RNF-01, RNF-02 | Teste de carga da issue #88 (pendente nesta branch) | p95 conforme `REQUISITOS.md` |
| RNF-03 | `test_upload_endpoints.py`, `test_full_media_flow.py` | Tempo de processamento da imagem |
| RNF-04 | Testes unitários de vídeo | Tempo de processamento do vídeo real |
| RNF-05, RNF-06 | Infraestrutura/ASG e teste de carga da issue #88 | Métricas e histórico no CloudWatch |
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
