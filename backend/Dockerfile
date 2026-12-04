# Dois targets (ADR-025, #65), publicados no GHCR pelo .github/workflows/images.yml:
#   api    → FastAPI (padrão: último estágio, usado pelos docker-compose sem "target")
#   worker → mesmo código + ffmpeg, consome a fila de processamento (#72)
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PATH=/opt/venv/bin:$PATH

WORKDIR /app

# Usuário sem privilégios: nem a API nem o worker precisam de root
RUN useradd --create-home --uid 1000 appuser

# Storage local (STORAGE_BACKEND=local): a API cria arquivos em /app/media ao iniciar
RUN mkdir -p /app/media && chown appuser:appuser /app/media

# Instala a aplicação num venv à parte: api e worker copiam só o venv, e a camada do
# ffmpeg do worker continua em cache quando o código muda.
# As versões vêm do uv.lock, como no CI: "pip install ." resolvia as mais novas e uma
# dependência indireta publicada depois do lock (opentelemetry-api 1.46.0) quebrou a API.
FROM base AS install
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
# Dependências primeiro: a camada só é refeita quando o pyproject.toml ou o uv.lock mudam.
# --locked falha se o uv.lock estiver desatualizado em relação ao pyproject.toml
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-install-project
COPY app ./app
# --no-editable: o pacote é copiado para o venv, que é o que os estágios finais levam
RUN uv sync --locked --no-editable

FROM base AS worker
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
COPY --from=install /opt/venv /opt/venv
COPY app ./app
USER appuser
CMD ["python", "-m", "app.worker"]

FROM base AS api
COPY --from=install /opt/venv /opt/venv
COPY app ./app

# Migrações: o entrypoint roda "alembic upgrade head" antes de subir a API
COPY alembic.ini ./
COPY alembic ./alembic
COPY entrypoint.sh ./
RUN chmod +x entrypoint.sh

USER appuser
EXPOSE 8000

ENTRYPOINT ["./entrypoint.sh"]
