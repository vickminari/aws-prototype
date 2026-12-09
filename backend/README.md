# Backend — API FastAPI

API do protótipo: cadastro, login com JWT, perfil de usuário e fluxo de upload de mídia. Python 3.12, FastAPI, SQLAlchemy 2, Pydantic v2.
Decisões completas em `docs/ARQUITETURA.md` (§5 backend, §6 testes).

## Como rodar

### Com Docker (API + PostgreSQL + fila + worker)

Na raiz do repositório:

```bash
docker compose up --build
```

Sobem quatro serviços: `db` (PostgreSQL), `api`, `elasticmq` (fila compatível com o SQS, ver
[Fila de processamento](#fila-de-processamento-sprint-2-71)) e `worker`.

A imagem instala as dependências pelo `uv.lock` (`uv sync --locked`), as mesmas versões do CI
e dos testes. Depois de mudar dependências no `pyproject.toml`, rode `uv lock` antes do build,
senão o build falha. Ao atualizar o lock, veja o aviso sobre o `opentelemetry-api` na ARQ §9.1.

- API: <http://localhost:8000/api/health> (`{"status": "ok", "db": "ok"}`; 503 se o banco não responder)
- Health do ALB: <http://localhost:8000/api/health/live> (`{"status": "ok"}`, sem consultar o banco; ADR-027)
- Swagger: <http://localhost:8000/api/docs>

O código em `backend/app` é montado no container com `--reload`: salvar um arquivo reinicia a API.
Ao subir, o container roda `alembic upgrade head` (ver [Migrações](#migrações-alembic)), a menos que `RUN_MIGRATIONS=0` (o worker da sprint 2 usa 0).
Variáveis opcionais vão em `backend/.env` (copie de `.env.example`); o `DATABASE_URL` do compose já aponta para o serviço `db`.
Sem `.env`, a API sobe em `ENVIRONMENT=dev` e aceita escritas (CSRF) vindas do frontend local
em `http://localhost:5173` e `http://127.0.0.1:5173`; defina `CSRF_TRUSTED_ORIGINS` para outras origens.

### Sem Docker (venv)

```bash
cd backend
python -m venv .venv            # ou: uv venv --python 3.12 .venv
.venv\Scripts\activate          # Windows  (Linux/macOS: source .venv/bin/activate)
pip install -e ".[dev]"         # ou: uv pip install -e ".[dev]"
cp .env.example .env            # ajuste se precisar
docker compose up -d db         # só o PostgreSQL (na raiz do repositório)
alembic upgrade head            # cria/atualiza as tabelas
uvicorn app.main:app --reload
```

## Como testar

```bash
cd backend
pytest                          # todos os testes
pytest --cov                    # com cobertura (meta: 70%, ARQ §6.3)
ruff check .                    # lint
ruff format .                   # formatação (o CI usa ruff format --check)
```

Testes ficam em `tests/unit/` (funções e services) e `tests/integration/` (rotas com `TestClient`).
Nome: `test_<acao>_<cenario>_<resultado>`, ex.: `test_register_with_existing_email_returns_409`.
Os testes não precisam de PostgreSQL: usam SQLite em memória, recriado a cada teste.

Os testes de vídeo e áudio com FFmpeg de verdade (`tests/unit/test_video_processing.py` e
`tests/unit/test_audio_processing.py`, marcador `ffmpeg`) geram as mídias na hora com
`ffmpeg -f lavfi` (`testsrc` e `sine`) e são **pulados** se `ffmpeg` e
`ffprobe` não estiverem no PATH (o motivo aparece no resumo do `pytest`). O CI instala o FFmpeg.
Para rodá-los localmente, instale o FFmpeg (Windows: `winget install Gyan.FFmpeg`;
Debian/Ubuntu: `apt install ffmpeg`); `pytest -m ffmpeg` roda só eles.

### Fixtures (`tests/conftest.py`)

| Fixture | O que entrega |
|---|---|
| `engine` | SQLite em memória (`StaticPool`, chaves estrangeiras ligadas) com as tabelas criadas |
| `db_session` | `Session` do SQLAlchemy; use para criar dados e conferir o que foi gravado |
| `app` | app FastAPI com `get_db` apontando para a `db_session` do teste |
| `client` | `TestClient(app)` sem CSRF: leituras e testes de rejeição de escrita |
| `csrf_client` | cliente com pré-sessão CSRF; envia `Origin` e `X-CSRF-Token` em toda requisição. Use no cadastro e em escritas com `auth_user` |
| `logged_user` / `logged_client` | login real (cookie HttpOnly) com CSRF renovado e vinculado ao `jti`; para testes de ponta a ponta |
| `user_factory` | `user_factory(username="maria", password="Outra-123")` cria e salva um usuário; campos omitidos recebem valores válidos e únicos. Senha padrão: `DEFAULT_PASSWORD` |
| `auth_user` | usuário criado e devolvido por `get_current_user` em todas as rotas (sem login); não combine com `logged_client` |
| `media_factory` | `media_factory(owner, media_type="video", video=VideoMetadata(...))` cria e salva um `MediaObject` válido (sem `owner`, cria um usuário). Com `persist=False` só devolve o objeto |

O app de teste confia somente na origem `http://testserver` (a do `TestClient`).
Toda escrita exige CSRF: um POST/PUT/PATCH/DELETE com `client` recebe 403.

```python
def test_read_me_returns_logged_user(client, auth_user):
    response = client.get("/api/users/me")

    assert response.json()["username"] == auth_user.username


def test_patch_me_with_real_session(logged_client):
    response = logged_client.patch("/api/users/me", json={"full_name": "Novo nome"})

    assert response.status_code == 200
```

## Estrutura de camadas (MVC + Service)

```
app/
├── main.py              # create_app(): routers, CORS, handlers de erro, docs em /api/docs
├── dependencies.py      # Depends: get_db, get_current_user (cookie, #9) e get_storage (local/S3, #11)
├── core/                # config.py (env), database.py (engine, SessionLocal, Base), security.py, exceptions.py
├── schemas/   (VIEW)    # Pydantic: o que entra e o que sai da API
├── controllers/ (CONTROLLER) # routers finos: recebem dependências e chamam UM método de service
├── services/  (SERVICE) # regras de negócio; NÃO importam fastapi
└── models/    (MODEL)   # entidades SQLAlchemy: User, RevokedToken e, na sprint 2, media.py (arquivos, metadados, versões, tags)
alembic/                 # env.py e versions/ (migrações); configuração em alembic.ini
```

Sentido das dependências: `controllers → services → models`, `services → core`. Nunca o contrário.

### Erros

Services lançam exceções de `app/core/exceptions.py`; o handler global em `main.py` responde
`{"detail": "mensagem", "code": "CODIGO"}` com o status da tabela `DOMAIN_ERROR_STATUS`:

| Exceção | HTTP |
|---|---|
| `EmailAlreadyExistsError`, `UsernameAlreadyExistsError` | 409 |
| `InvalidCredentialsError`, `InvalidTokenError` | 401 (com `WWW-Authenticate: Cookie realm="api"`) |
| `WrongPasswordError` | 400 |
| `InvalidImageError` | 422 |
| `NotFoundError` | 404 |
| `DatabaseUnavailableError` (health check) | 503 |
| `QuotaExceededError` (cota de 100 MB) | 413 |
| `FileTooLargeError`, `UnsupportedFileError` | 422 |
| `UploadNotPendingError`, `UploadMissingError` | 409 |
| outra subclasse de `DomainError` | 400 |
| qualquer outra exceção | 500 `INTERNAL_ERROR` (mensagem real só no log) |

Nunca use `HTTPException` em services.

### Usuário autenticado nos testes

`get_current_user` autentica pelo cookie HttpOnly do login (ver
[Login, logout, cookies e CSRF](#login-logout-cookies-e-csrf-issue-9)). Para testar uma rota
protegida sem passar pelo login, use a fixture `auth_user`
(ver [Fixtures](#fixtures-testsconftestpy)), que faz o override abaixo; em escritas,
combine-a com `csrf_client`:

```python
app.dependency_overrides[get_current_user] = lambda: usuario_de_teste
```

Para `get_storage`, faça o override do mesmo jeito. Em desenvolvimento, o backend local
grava em `backend/media` e serve os arquivos em `/api/media`; em produção, configure
`STORAGE_BACKEND=s3` e `S3_BUCKET`. O backend usa a role da instância/ambiente AWS e
gera URLs pré-assinadas com validade de uma hora, sem access keys no código.

O upload de avatar é `POST /api/users/me/avatar` com multipart `file`; JPEG, PNG e WebP
são aceitos pela assinatura binária, com limite de 2 MB. O segundo upload remove o
objeto anterior, e `DELETE /api/users/me/avatar` remove a imagem atual.

## Cadastro (issue #8)

`POST /api/auth/register` recebe JSON com `full_name`, `username`, `email`,
`password` e `description` opcional. Retorna **201** com `UserRead`: UUID,
nome, username, email, descrição, `profile_image_url` (inicialmente `null`)
e data de criação. A senha é armazenada somente como hash Argon2id.

Email e username são normalizados em minúsculas antes de verificar unicidade.
Conflitos retornam **409** com `EMAIL_ALREADY_EXISTS` ou
`USERNAME_ALREADY_EXISTS`. Entradas inválidas retornam **422** com erros em
`detail` (`loc`, `msg`, `type`), sem os valores enviados ou contexto interno.
O handler de validação aplica essa remoção às requisições da API.

Exemplos de entrada, saída e conflitos estão em `/api/docs`.
O cadastro não emite JWT nem cookie; login, HttpOnly e CSRF pertencem à #9.

Validações: nome não vazio (até 120 caracteres); username de 3 a 30 caracteres
com letras ASCII, números, ponto ou sublinhado; email válido (até 254 caracteres);
senha com ao menos 8 caracteres, uma letra e um número; descrição opcional
de até 500 caracteres. A senha não é normalizada nem tem espaços removidos.

Exemplo local com dados fictícios:

```bash
curl -i http://localhost:8000/api/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"full_name":"Maria Silva","username":"maria.silva","email":"maria@example.com","password":"Senha123"}'
```

Repetir o cadastro retorna 409. A resposta 422 é descrita por
`ValidationErrorRead` no Swagger; seu `detail` é uma lista de erros por campo,
enquanto erros de domínio 409 usam `detail` textual e `code`.

Testes específicos do cadastro:

```bash
pytest tests/unit/test_user_schemas.py tests/unit/test_auth_service.py tests/integration/test_register.py
```

## Banco de dados

- Modelos em `app/models/`, herdando de `Base` (`app/core/database.py`). Use só tipos genéricos
  do SQLAlchemy (os testes rodam em SQLite) e `UTCDateTime` para datas: devolve sempre data com
  fuso UTC, também no SQLite.
- Services recebem a `Session` por parâmetro (`db: Session = Depends(get_db)` no controller) e
  fazem `db.commit()`. Unicidade de email/username é garantida por índice único no banco
  (`IntegrityError`); o service deve checar antes e lançar a exceção de domínio.
- Modelo novo: importe-o em `app/models/__init__.py`, senão o Alembic não o enxerga.

### Mídia e cota (sprint 2, #64)

- `models/media.py`: `MediaObject` (um por arquivo enviado), `ImageMetadata`, `VideoMetadata` e
  `AudioMetadata` (1:1, apagados junto com o arquivo), `MediaVariant` (versões de vídeo,
  `UNIQUE(media_id, label)`), `Tag` (`UNIQUE(owner_id, name)`) e a tabela `media_tags`.
  Tipos e status aceitos são conferidos por CHECK no banco. Detalhes na ARQ §5.4.
- `users.storage_used_bytes`: cota usada, só com os originais (ADR-022). Quem altera é o
  `services/quota_service.py`:
  - `reserve(db, user_id, n, quota_bytes=...)`: um único `UPDATE ... WHERE storage_used_bytes + n <= quota`,
    atômico também com uploads simultâneos; sem espaço, lança `QuotaExceededError` com os MB livres;
  - `release(db, user_id, n)`: devolve bytes sem deixar o valor negativo;
  - `usage(db, user_id, quota_bytes=...)`: uso atual.

  As funções não fazem commit: quem chama confirma junto com o registro do arquivo.
- Contratos da API em `schemas/file.py` (`UploadInit`, `UploadTicket`, `FileSummary`,
  `FileDetail`, `FileUpdate`, `FilePage`, `StorageUsageRead`), usados pelas #69 e #70.

### Validar upload local (#69)

O Compose usa `STORAGE_BACKEND=local` por padrão. O fluxo continua em três etapas: iniciar
em `POST /api/files/uploads`, enviar o formulário assinado para `POST
/api/files/_local-upload` e concluir em `POST /api/files/{id}/complete`. O endpoint local
confere a assinatura, o tipo e o limite do formulário; não exige cookie nem token CSRF.

1. Suba a API e o PostgreSQL seguindo [Como rodar localmente](../README.md#como-rodar-localmente).
2. Com a interface de upload da #76 disponível, autentique-se no frontend e envie uma imagem
   aceita. Confirme que ela aparece no Drive como pronta e que a cota reflete o tamanho real.
   Áudio e vídeo são aceitos para processamento e retornam como `queued`.
3. Para verificar a API sem o navegador, rode os testes de integração locais:

   ```bash
   cd backend
   pytest tests/integration/test_upload_endpoints.py tests/integration/test_local_storage_upload.py
   ```

Os testes usam storage temporário; não precisam de S3 nem de credenciais AWS.

### Processamento de vídeo (sprint 2, #73)

Services puros em `services/processing/` (recebem caminhos e não acessam S3, fila nem banco):

- `ffmpeg.py`: `probe(path)` (JSON do ffprobe) e `run(args)` (ffmpeg), sempre com lista de
  argumentos, timeout (30 s / 900 s) e entrada restrita a arquivo local dos formatos aceitos.
  Arquivo ilegível → `InvalidMediaError`; FFmpeg ausente, timeout ou falha → `MediaProcessingError`
  (`PROCESSING_ERROR`, retentável).
- `video.py`: `process_video(original, saida, max_duration_seconds=...)` devolve um `VideoResult`
  com `properties` (para `video_metadata`), `thumbnail_path` (`thumb.jpg`, 1º quadro, até 320 px
  de largura), `variants` (para `media_variants`, maior primeiro) e `default_variant`. Acima do
  limite lança `VideoTooLongError` (`VIDEO_TOO_LONG`) sem gerar nada. Regras de versões no ADR-023.

  | Original | Versões |
  |---|---|
  | MP4 H.264 1920×1080 | `1080p` = original, `720p.mp4`, `480p.mp4` |
  | AVI 1280×720 | `720p.mp4` (transcodificado), `480p.mp4` |
  | MP4 H.264 1080×1920 (vertical) | `1080p` = original, `720p.mp4` (720×1280), `480p.mp4` |
  | MP4 H.264 640×360 | `360p` = original |
  | MP4 H.264 3840×2160 | `1080p.mp4`, `720p.mp4`, `480p.mp4` (original só para download) |

### Processamento de áudio (sprint 2, #74)

`services/processing/audio.py`, também puro e usando os wrappers de `ffmpeg.py`:

- `process_audio(original, saida)` devolve um `AudioResult` com `properties` (para
  `audio_metadata`: `duration_seconds`, `bitrate`, `sample_rate`, `channels` e `codec`) e
  `thumbnail_path`: a capa embutida (MP3/FLAC) como `thumb.jpg` de até 320 px de largura, ou
  `None` se não houver capa ou se ela estiver ilegível (o áudio não falha por causa da capa).
- O original é reproduzido como está, sem transcodificar. Sem faixa de áudio ou sem duração
  conhecida → `InvalidMediaError` (`INVALID_MEDIA`).
- Limitação conhecida: OGG/Vorbis não toca no Safari anterior ao 17 (macOS) e ao 17.4 (iOS);
  MP3, WAV e FLAC tocam nos navegadores atuais.

  | Original | Codec informado | Miniatura |
  |---|---|---|
  | MP3 (com ou sem capa) | `mp3` | `thumb.jpg` se tiver capa |
  | WAV | `pcm_s16le` (ou outro PCM) | — |
  | OGG | `vorbis` (ou `opus`) | — |
  | FLAC (com ou sem capa) | `flac` | `thumb.jpg` se tiver capa |

### Fila de processamento (sprint 2, #71)

`services/queue/` segue o padrão do storage (ARQ §5.10): a interface `QueueService`
(`publish`, `receive`, `delete`, `extend_visibility`) e duas implementações, escolhidas pela
`create_queue(settings)` conforme `QUEUE_BACKEND`:

| Implementação | Onde | Observação |
|---|---|---|
| `InMemoryQueueService` (`memory`) | testes e `uvicorn` sem Docker | só dentro do processo: a API e o worker não a compartilham |
| `SqsQueueService` (`sqs`) | compose de dev (ElasticMQ) e produção (SQS) | boto3 com long polling; `receive_count` vem de `ApproximateReceiveCount` |

O upload de vídeo e áudio publica `{"file_id", "media_type", "requested_at"}` depois do
commit no banco; o worker consome a mensagem (ver [Worker](#worker-de-processamento-sprint-2-72)).
Sem Docker (`QUEUE_BACKEND=memory`), a fila fica dentro do processo da API e nada a consome:
o arquivo fica `queued`.

**Fila local (ElasticMQ):** o `docker-compose.yml` sobe a `softwaremill/elasticmq-native`
na porta 9324, com a `proto2-media-jobs` (visibilidade de 1800 s, long polling de 20 s,
redrive após 3 recebimentos) e a `proto2-media-jobs-dlq`, declaradas em
`infra/dev/elasticmq.conf`, os mesmos atributos da fila da AWS (ARQ §8.12). A `api` e o
`worker` já recebem `QUEUE_BACKEND=sqs`, `SQS_QUEUE_URL`, `AWS_ENDPOINT_URL` e credenciais
fictícias pelo compose; não é preciso `backend/.env`. A imagem `-native` não tem interface
web: inspecione as filas pela API do SQS na porta 9324.

```bash
export AWS_ACCESS_KEY_ID=dev AWS_SECRET_ACCESS_KEY=dev AWS_DEFAULT_REGION=us-east-2
Q=http://localhost:9324/000000000000/proto2-media-jobs

aws --endpoint-url http://localhost:9324 sqs list-queues
# Quantas mensagens estão na fila (visíveis) e em processamento (invisíveis)
aws --endpoint-url http://localhost:9324 sqs get-queue-attributes --queue-url $Q \
  --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible
# Ver uma mensagem sem consumir: o visibility timeout 0 a devolve à fila na hora
aws --endpoint-url http://localhost:9324 sqs receive-message --queue-url $Q \
  --visibility-timeout 0 --attribute-names ApproximateReceiveCount
# Esvaziar a fila (a DLQ: troque o final da URL por proto2-media-jobs-dlq)
aws --endpoint-url http://localhost:9324 sqs purge-queue --queue-url $Q
```

Sem a AWS CLI instalada, rode-a pelo Docker, na rede do compose (o endpoint passa a ser
`http://elasticmq:9324`, e a `Q` também usa `elasticmq` no lugar de `localhost`):

```bash
alias aws='docker run --rm --network aws-prototype_default -e AWS_ACCESS_KEY_ID=dev \
  -e AWS_SECRET_ACCESS_KEY=dev -e AWS_DEFAULT_REGION=us-east-2 amazon/aws-cli'
aws --endpoint-url http://elasticmq:9324 sqs list-queues
```

Também funciona pelo boto3 com `uv run python` (`boto3.client("sqs",
endpoint_url="http://localhost:9324", region_name="us-east-2")`). As mensagens ficam só na
memória do ElasticMQ: `docker compose down` (ou reiniciar o serviço) esvazia as filas.

Cuidados:

- O boto3 lê `AWS_ENDPOINT_URL` sozinho, para **todos** os clientes: dentro da `api` e do
  `worker` do compose, um S3 também iria para o ElasticMQ. Por isso o compose de dev usa
  `STORAGE_BACKEND=local`; para testar com S3 de verdade, rode sem essas variáveis.
- A `api` e o `worker` compartilham o volume `media` (`/app/media`), para o worker ler os
  originais gravados pelo storage local. `docker compose down -v` apaga esse volume e o banco.

### Worker de processamento (sprint 2, #72)

`python -m app.worker` (serviço `worker` do compose, imagem com FFmpeg) consome a
`proto2-media-jobs` uma mensagem por vez e chama `processing_service.process_job`, que leva o
vídeo ou o áudio de `queued` a `ready` (ou `failed`). Regras completas na ARQ §5.10:

| Situação | Arquivo | Mensagem |
|---|---|---|
| Sucesso | `ready`, com metadados, miniatura e versões | apagada |
| `INVALID_MEDIA` ou `VIDEO_TOO_LONG` | `failed` | apagada |
| Erro transitório (S3, banco, FFmpeg) | continua `processing` | volta após 30 min (visibility timeout) |
| Erro transitório no 3º recebimento | `failed` (`PROCESSING_ERROR`) | vai para a DLQ |
| Arquivo já pronto, com falha ou excluído | — | apagada |
| `SIGTERM` durante o job | continua `processing` | devolvida na hora para outro worker |

Acompanhar um job no compose:

```bash
docker compose logs -f worker        # "Job do arquivo <file_id> (recebimento 1 de 3)" ... "concluído: ready"
docker compose up -d --build worker  # o worker não tem hot reload: rebuild depois de mudar o código
```

O upload pelo frontend é a #76; até lá, o fluxo pode ser feito pela API (Swagger em
`/api/docs`): `POST /api/files/uploads` → enviar `fields` + arquivo para a `url` devolvida →
`POST /api/files/{id}/complete` (202 `queued`) → `GET /api/files/{id}` até `ready`.

#### Testes com FFmpeg pelo Docker

Sem FFmpeg instalado, os testes marcados `ffmpeg` são pulados. Para rodá-los sem instalar nada,
use um container descartável com Python 3.12 e o FFmpeg do Debian (o mesmo da imagem do
worker). Na **raiz** do repositório (os testes do script S3 usam `infra/`):

```bash
docker run --rm -v "$PWD":/repo -w /repo/backend \
  -e UV_PROJECT_ENVIRONMENT=/tmp/venv -e UV_LINK_MODE=copy python:3.12-slim sh -c "\
  apt-get update -qq && apt-get install -y -qq --no-install-recommends ffmpeg >/dev/null && \
  pip install -q --root-user-action=ignore uv==0.13.6 && uv sync -q --locked --extra dev && \
  uv run --no-sync pytest -q"          # ou: pytest -m ffmpeg, só os de FFmpeg
```

O venv do container fica em `/tmp/venv`, sem tocar no `.venv` local.

### Migrações (Alembic)

Toda mudança de modelo gera uma migração (ARQ §5.9). Com o PostgreSQL do compose rodando:

```bash
cd backend
alembic revision --autogenerate -m "adiciona coluna x em users"   # gera alembic/versions/<data>_<rev>_*.py
alembic upgrade head            # aplica as pendentes
alembic downgrade -1            # desfaz a última
alembic current                 # mostra a versão do banco
```

Revise o arquivo gerado antes do commit: o autogenerate não detecta tudo (ex.: renomear coluna
vira apagar + criar). Na sprint 2 as migrações seguem o padrão *expand/contract* (ARQ §5.9):
durante o deploy a versão antiga e a nova da API convivem, então nunca remova nem renomeie uma
coluna que a versão anterior ainda usa. No PostgreSQL, o `alembic/env.py` pega um
`pg_advisory_lock` antes de migrar: com várias instâncias subindo juntas, só uma migra por vez. O teste `tests/unit/test_migrations.py` aplica todas as migrações num
SQLite e falha se o resultado divergir dos modelos, ou seja, se faltar uma migração.

## Como adicionar um endpoint (passo a passo)

Exemplo: `GET /api/users/me`.

1. **Teste primeiro** em `tests/integration/test_users.py` (commit `test(...)`):
   status esperado, corpo da resposta e erros previstos na issue.
2. **Schema** (View) em `app/schemas/user.py`: `UserRead(BaseModel)` com os campos de saída
   e `json_schema_extra` com um exemplo.
3. **Service** em `app/services/user_service.py`: função com a regra de negócio e docstring
   (estilo Google, com `Raises:`). Erros = exceções de `core/exceptions.py`.
4. **Controller** em `app/controllers/user_controller.py`, com no máximo ~10 linhas:

   ```python
   router = APIRouter(prefix="/users", tags=["users"])


   @router.get(
       "/me",
       response_model=UserRead,
       summary="Retorna o usuário logado",
       responses={401: error_response("Não autenticado", InvalidTokenError)},
   )
   def read_me(current_user: User = Depends(get_current_user)):
       return user_service.to_read(current_user)
   ```

5. **Registre o router** em `create_app()` (`app/main.py`):
   `app.include_router(user_controller.router, prefix=API_PREFIX)`.
6. Exceção nova? Crie em `core/exceptions.py` (`code` + `message`) e, se o status não for 400,
   adicione em `DOMAIN_ERROR_STATUS` no `main.py`. Documente-a na rota com
   `error_response(...)`: assim o Swagger mostra o exemplo certo para cada status.
7. Rode `pytest` e `ruff check .`, commit `feat(...)`; depois `refactor(...)` se houver melhoria.
8. Variável de ambiente nova? Adicione em `core/config.py`, `.env.example` e na ARQ §5.8.

## Variáveis de ambiente

### Segurança (issue #7)

`app/core/security.py` fornece `hash_password`, `verify_password`,
`create_access_token(user_id)` e `decode_access_token(token)`, sem importar FastAPI.
As senhas usam Argon2id com salt aleatório. Os JWTs usam HS256 e exigem `sub`,
`jti`, `iat` e `exp`; assinatura, algoritmo e validade são verificados antes de
retornar os dados. Token inválido gera a exceção de domínio `InvalidTokenError`.

`JWT_EXPIRE_MINUTES` deve ser positivo (padrão atual: 60 minutos).
Em produção, `JWT_SECRET` deve ser gerado aleatoriamente, ter ao menos 32 bytes
de entropia e ser exclusivo desta aplicação. Não reutilize o segredo de desenvolvimento.
O JWT é assinado, não criptografado: não inclua senhas ou outros segredos no payload.

Essas funções independem do transporte: cookie e header são definidos na camada
HTTP. Decodificar um token não basta para autorizar uma requisição: `get_current_user`
também consulta a revogação do `jti` e o usuário ativo (ver seção seguinte).

O transporte escolhido para o navegador é **JWT em cookie HttpOnly**.
O [registro da decisão](../docs/DECISAO_AUTENTICACAO.md) define o contrato futuro
de login/logout, proteção CSRF e os ajustes nas issues de frontend e deploy.
A integração HTTP será implementada na #9; os handlers descritos acima ainda
refletem o esqueleto atual.

### Login, logout, cookies e CSRF (issue #9)

`controllers/auth_cookies.py` centraliza criação e remoção do cookie de acesso:
`access_token` em dev/test e `__Host-access_token` em produção. Ambos usam
`HttpOnly`, `SameSite=Lax`, `Path=/`, sem `Domain`; produção sempre usa `Secure`.
A duração configurada é `JWT_EXPIRE_MINUTES * 60` segundos. Os helpers não
validam o JWT. A criação do cookie está integrada ao login e a remoção, ao logout.

| Variável | Desenvolvimento/testes | Produção |
|---|---|---|
| `CSRF_SECRET` | Padrão local se omitida | Segredo aleatório exclusivo, mínimo 32 caracteres; não aceita o padrão local |
| `CSRF_TRUSTED_ORIGINS` | Lista explícita HTTP(S), por exemplo `http://localhost:5173` | Lista explícita HTTPS obrigatória, por exemplo `https://app.example.com` |
| `CSRF_EXPIRE_MINUTES` | `60`, configurável e positivo | `60`, configurável e positivo |

`CSRF_SECRET` deve ser diferente de `JWT_SECRET`; gere os dois independentemente
e provisione o novo segredo via Parameter Store na #21. Comprimento mínimo não
substitui geração aleatória. Nunca use os valores fictícios dos testes no deploy.

Origens são separadas por vírgula e incluem esquema, host e porta opcional,
sem credenciais, caminhos, query, fragmento ou curingas. A barra final é removida.
O padrão vazio não autoriza origens. Essa lista é separada de `CORS_ORIGINS`:
mesmo servindo frontend/API na mesma origem, configure a origem pública em CSRF.

`GET /api/auth/csrf` inicia/reutiliza uma pré-sessão assinada e retorna
`{"csrf_token":"..."}` com `Cache-Control: no-store`. Define cookies HttpOnly
`csrf_session` e `csrf_token` (prefixados com `__Host-` e `Secure` em produção).
Envie o token retornado em `X-CSRF-Token`; ele é público e distinto do JWT.

`core/csrf.py` usa HMAC-SHA256, nonce aleatório, vínculo com a sessão e expiração.
O prazo padrão de 60 minutos afeta CSRF/pré-sessão, não renova nem revoga JWTs.
A pré-sessão tem expiração assinada própria: recarregar o endpoint não prolonga
indefinidamente a mesma pré-sessão. Na segunda metade da validade, o endpoint cria
outra pré-sessão, e nenhum token vence depois da pré-sessão a que está vinculado.

Enquanto o token do cookie for válido para a sessão atual e tiver ao menos metade da
validade pela frente, `GET /api/auth/csrf` devolve o mesmo token. Assim, várias abas
(que compartilham cookies) e navegações vindas de outro site não invalidam o token
que uma aba já guarda em memória. Perto do vencimento, o endpoint emite outro; se uma
escrita receber 403 `CSRF_INVALID`, busque novo token e repita uma vez.

`require_csrf` valida primeiro `Origin` ou, apenas quando ausente, a origem do
`Referer`. Depois exige cookie/header iguais e assinatura válida vinculada à
pré-sessão ou ao `jti` do JWT válido. Com cookie JWT presente não há fallback
para pré-sessão se o JWT estiver inválido. Falhas retornam 403 com `CSRF_INVALID`.

Fluxo de login para o frontend (#12):

1. `GET /api/auth/csrf`: receba os cookies e guarde `csrf_token` em memória.
2. `POST /api/auth/login`: envie `username` (ou email) e `password` em
   `application/x-www-form-urlencoded`, mais `X-CSRF-Token` e os cookies.
   Identificador com `@` é buscado só como email; sem `@`, só como username.
   Cadastro e `PATCH /api/users/me` impedem username com `@` e email sem `@`,
   então uma conta não consegue capturar o login de outra.
3. Sucesso: 200 com `{"detail":"Login realizado"}`, `Cache-Control: no-store`,
   cookie JWT HttpOnly e cookie CSRF renovado. A pré-sessão é removida; o JWT
   nunca aparece no JSON. Se o navegador já tinha sessão (novo login ou troca de
   conta), o `jti` anterior é revogado. Credenciais incorretas e usuário inativo retornam 401
   com a mesma mensagem; erro de origem/CSRF retorna 403; formulário inválido, 422.
4. Busque novamente `/api/auth/csrf` para ler o novo token CSRF vinculado ao `jti`.
   O token antigo não autoriza escritas, mesmo restaurando os cookies da pré-sessão.

O bootstrap com JWT expirado/adulterado remove o cookie de acesso inválido e
permite obter pré-sessão para novo login. Isso não autentica usuário nem autoriza
escritas.

`create_app` registra `require_csrf` como dependência global: toda rota de escrita
(`POST`, `PUT`, `PATCH`, `DELETE`), inclusive as que forem criadas depois, exige
origem confiável e `X-CSRF-Token` antes da autenticação e da execução da rota.
Isso cobre cadastro, login, logout, perfil, senha e upload/remoção de avatar.
Leituras (`GET`, `HEAD`, `OPTIONS`) não são afetadas e não devem alterar dados.
O FastAPI lê e valida o corpo antes das dependências: JSON malformado de outra
origem recebe 422 em vez de 403, e um upload é lido antes da recusa. Nenhuma
operação é executada sem CSRF válido; validar antes do corpo exigiria middleware.
O OpenAPI documenta o 403 `CSRF_INVALID` em cada escrita, e
`tests/integration/test_write_protection.py` verifica todas as escritas listadas
no OpenAPI, falhando se uma nova rota escapar da proteção.

Rotas protegidas usam `get_current_user`, que lê somente o cookie de acesso do
ambiente atual, valida o JWT e chama `auth_service.get_session_user`. Esse service
exige `sub` com o UUID canônico emitido no login, rejeita `jti` presente em
`revoked_tokens` e usuário inexistente ou inativo. Qualquer falha, inclusive cookie
ausente, retorna 401 com `INVALID_TOKEN`, nunca 500. Não há fallback para
`Authorization: Bearer`, nem para o nome de cookie do outro ambiente. O OpenAPI
descreve o esquema `CookieAuth` (`apiKey` em cookie); após o login no próprio
Swagger, o navegador envia o cookie automaticamente. Respostas 401 trazem
`WWW-Authenticate: Cookie realm="api"`: a RFC 9110 exige um desafio, e anunciar
`Bearer` induziria clientes a usar um mecanismo que a API não aceita. As escritas
pelo Swagger também exigem `X-CSRF-Token`; prefira o frontend ou os testes.

`POST /api/auth/logout` exige origem confiável e `X-CSRF-Token` vinculado à sessão
(o mesmo fluxo das demais escritas). Não usa `get_current_user`: revoga o `jti` do
cookie via `auth_service.logout`, gravando em `revoked_tokens` a expiração original
do JWT, e remove os cookies de acesso, `csrf_token` e `csrf_session` com os mesmos
atributos da criação. Responde 204 sem corpo e com `Cache-Control: no-store`.

- Logout é idempotente: repetir com uma cópia dos cookies (outra aba, por exemplo)
  retorna 204 sem duplicar a revogação, inclusive em gravações concorrentes.
- Repetir no mesmo navegador, já sem cookies, retorna 403 `CSRF_INVALID`; o
  frontend (#14) deve tratar isso como sessão já encerrada, nunca como erro 500.
- Somente com pré-sessão (sem JWT) retorna 204 sem nada a revogar. O mesmo vale
  para JWT de usuário já removido do banco: o token não autentica mais e o
  logout apenas limpa os cookies, sem violar a chave estrangeira.
- Uma cópia do JWT revogado recebe 401 nas rotas protegidas; outras sessões do
  mesmo usuário continuam válidas, e um novo login funciona normalmente.
Não há fallback automático para cookie sem `Secure` em produção.

Ver [`.env.example`](.env.example) e ARQ §5.8. Em `ENVIRONMENT=prod` a API não sobe se
`JWT_SECRET` tiver menos de 32 caracteres ou for o padrão de desenvolvimento, nem com
`STORAGE_BACKEND=s3` sem `S3_BUCKET`. Em qualquer ambiente, `QUEUE_BACKEND=sqs` exige `SQS_QUEUE_URL`.

### Sprint 2 (#64)

| Variável | Padrão | Uso |
|---|---|---|
| `USER_QUOTA_BYTES` | `104857600` | Cota por usuário (100 MB), só originais |
| `MAX_UPLOAD_BYTES` | `104857600` | Limite por arquivo |
| `UPLOAD_URL_EXPIRE_SECONDS` | `900` | Validade do POST pré-assinado |
| `PENDING_UPLOAD_TTL_MINUTES` | `60` | Depois disso, upload não concluído é liberado |
| `QUEUE_BACKEND` | `memory` | `memory` ou `sqs` (#71); o compose de dev já define `sqs` |
| `SQS_QUEUE_URL` / `AWS_ENDPOINT_URL` | vazias | Fila de processamento; endpoint só para o ElasticMQ do dev (#71), vale para todo cliente boto3 |
| `RUN_MIGRATIONS` | `1` | `0` no worker: o `entrypoint.sh` pula o `alembic upgrade head` |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `3` / `2` | Pool por processo no PostgreSQL; com várias instâncias a soma precisa caber no RDS |
| `DB_POOL_TIMEOUT` | `10` | Segundos de espera por conexão (e por vaga no `SessionLimiter`) antes do 503 `DATABASE_UNAVAILABLE` (ADR-038) |
| `VIDEO_MAX_DURATION_SECONDS` | `600` | Vídeo mais longo falha com `VIDEO_TOO_LONG` (#73) |
