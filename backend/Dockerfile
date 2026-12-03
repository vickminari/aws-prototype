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
# ffmpeg do worker continua em cache quando o código muda
FROM base AS install
RUN python -m venv /opt/venv
COPY pyproject.toml README.md ./
COPY app ./app
RUN pip install .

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
