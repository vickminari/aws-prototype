"""Job de processamento de vídeo e áudio, executado pelo worker (ARQ §5.10, #72).

`process_job` roda em três etapas, cada uma com a sua transação, para não segurar o
banco enquanto o FFmpeg trabalha:

1. **Reserva:** `UPDATE ... SET status = 'processing', attempts = attempts + 1
   WHERE status IN ('queued', 'processing')`. Nenhuma linha afetada (arquivo pronto,
   com falha ou excluído) → o job é ignorado. `processing` também é aceito para que uma
   mensagem devolvida à fila (worker encerrado ou erro transitório) seja refeita.
2. **Processamento:** baixa o original para um diretório temporário, chama o service da
   #73 (vídeo) ou da #74 (áudio) e envia miniatura e versões com chaves determinísticas.
3. **Gravação:** confere de novo o arquivo (com `FOR UPDATE`), troca metadados e versões
   e marca `ready`.

Erros: `InvalidMediaError`/`VideoTooLongError` são permanentes (`failed` na hora).
Qualquer outro erro propaga e o arquivo continua `processing`; o worker decide entre
repetir (a mensagem volta à fila) e desistir no 3º recebimento (`mark_failed`).
"""

import logging
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import utcnow
from app.core.exceptions import InvalidMediaError, VideoTooLongError
from app.models import AudioMetadata, MediaObject, MediaVariant, VideoMetadata
from app.services.processing.audio import AudioResult, process_audio
from app.services.processing.video import VideoResult, process_video
from app.services.storage import StorageService

JobResult = Literal["ready", "failed", "skipped"]
VideoProcessor = Callable[..., VideoResult]
AudioProcessor = Callable[..., AudioResult]

# Status em que um job ainda pode (re)começar; imagens não passam pela fila
CLAIMABLE_STATUSES = ("queued", "processing")
QUEUED_MEDIA_TYPES = ("video", "audio")
PERMANENT_ERRORS = (InvalidMediaError, VideoTooLongError)

logger = logging.getLogger(__name__)


def process_job(
    db: Session,
    storage: StorageService,
    file_id: UUID,
    settings: Settings,
    *,
    video_processor: VideoProcessor = process_video,
    audio_processor: AudioProcessor = process_audio,
) -> JobResult:
    """Processa um vídeo ou áudio da fila e devolve o resultado do job.

    `ready`: metadados gravados. `failed`: erro permanente gravado em `error_code`.
    `skipped`: nada a fazer (arquivo inexistente, já pronto, com falha ou excluído
    durante o processamento). Erros transitórios propagam.
    """
    claimed = _claim(db, file_id)
    if claimed is None:
        logger.info("Job ignorado: arquivo %s não está aguardando processamento", file_id)
        return "skipped"
    media_type, owner_id, original_key, extension = claimed
    prefix = f"users/{owner_id}/{media_type}s/{file_id}"
    uploaded: list[str] = []

    try:
        with TemporaryDirectory(prefix="media-job-") as directory:
            original_path = Path(directory) / f"original.{extension}"
            output_dir = Path(directory) / "output"
            storage.download_to(original_key, original_path)
            if media_type == "video":
                result = video_processor(
                    original_path,
                    output_dir,
                    max_duration_seconds=settings.video_max_duration_seconds,
                )
                thumbnail_key, variants = _upload_video(
                    storage, result, prefix, original_key, uploaded
                )
                metadata = VideoMetadata(media_id=file_id, **asdict(result.properties))
            else:
                result = audio_processor(original_path, output_dir)
                thumbnail_key = _upload_thumbnail(storage, result.thumbnail_path, prefix, uploaded)
                variants = []
                metadata = AudioMetadata(media_id=file_id, **asdict(result.properties))
    except PERMANENT_ERRORS as error:
        _delete_quietly(storage, uploaded)
        logger.info("Arquivo %s inválido para processamento: %s", file_id, error.code)
        return "failed" if mark_failed(db, file_id, error.code) else "skipped"
    except Exception:
        # Erro transitório: o próximo recebimento refaz o job; as chaves são as mesmas
        _delete_quietly(storage, uploaded)
        raise

    return _save(db, storage, file_id, thumbnail_key, metadata, variants, uploaded)


def mark_failed(db: Session, file_id: UUID, error_code: str) -> bool:
    """Marca `failed` um arquivo ainda na fila ou em processamento.

    Usado no erro permanente e pelo worker quando desiste de um erro transitório
    (3º recebimento). Não toca em arquivo pronto ou excluído; devolve se marcou.
    """
    marked = db.execute(
        update(MediaObject)
        .where(MediaObject.id == file_id, MediaObject.status.in_(CLAIMABLE_STATUSES))
        .values(status="failed", error_code=error_code)
    ).rowcount
    db.commit()
    return marked == 1


def _claim(db: Session, file_id: UUID) -> tuple[str, UUID, str, str] | None:
    row = db.execute(
        update(MediaObject)
        .where(
            MediaObject.id == file_id,
            MediaObject.status.in_(CLAIMABLE_STATUSES),
            MediaObject.media_type.in_(QUEUED_MEDIA_TYPES),
        )
        .values(status="processing", attempts=MediaObject.attempts + 1, error_code=None)
        .returning(
            MediaObject.media_type,
            MediaObject.owner_id,
            MediaObject.storage_key,
            MediaObject.extension,
        )
    ).one_or_none()
    db.commit()
    return None if row is None else tuple(row)


def _upload_video(
    storage: StorageService,
    result: VideoResult,
    prefix: str,
    original_key: str,
    uploaded: list[str],
) -> tuple[str | None, list[MediaVariant]]:
    thumbnail_key = _upload_thumbnail(storage, result.thumbnail_path, prefix, uploaded)
    variants = []
    for variant in result.variants:
        if variant.is_original:
            # Versão de topo compatível com o navegador: o próprio original, sem cópia
            key = original_key
        else:
            key = f"{prefix}/{variant.label}.mp4"
            storage.upload_file(key, variant.path, "video/mp4")
            uploaded.append(key)
        variants.append(
            MediaVariant(
                label=variant.label,
                width=variant.width,
                height=variant.height,
                size_bytes=variant.size_bytes,
                storage_key=key,
                is_original=variant.is_original,
            )
        )
    return thumbnail_key, variants


def _upload_thumbnail(
    storage: StorageService, path: Path | None, prefix: str, uploaded: list[str]
) -> str | None:
    if path is None:
        return None
    key = f"{prefix}/thumb.jpg"
    storage.upload_file(key, path, "image/jpeg")
    uploaded.append(key)
    return key


def _save(
    db: Session,
    storage: StorageService,
    file_id: UUID,
    thumbnail_key: str | None,
    metadata: VideoMetadata | AudioMetadata,
    variants: list[MediaVariant],
    uploaded: list[str],
) -> JobResult:
    media = db.scalars(
        select(MediaObject)
        .where(MediaObject.id == file_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if media is None:
        db.rollback()
        # Excluído durante o processamento: o que foi enviado ficaria órfão no storage
        _delete_quietly(storage, uploaded)
        logger.info("Arquivo %s excluído durante o processamento; resultado descartado", file_id)
        return "skipped"
    if media.status != "processing":
        # Outro worker terminou o mesmo job (entrega repetida). As chaves são as mesmas,
        # então os arquivos enviados são os dele: não apague nada
        db.rollback()
        logger.info("Arquivo %s já concluído por outro worker (%s)", file_id, media.status)
        return "skipped"

    # Troca o resultado anterior (job repetido): apaga antes de inserir, por causa do
    # UNIQUE(media_id, label) das versões
    for model in (MediaVariant, VideoMetadata, AudioMetadata):
        db.execute(delete(model).where(model.media_id == file_id))
    db.expire(media, ["variants", "video", "audio"])

    if isinstance(metadata, VideoMetadata):
        media.video = metadata
    else:
        media.audio = metadata
    media.variants = variants
    media.thumbnail_key = thumbnail_key
    media.status = "ready"
    media.error_code = None
    media.processed_at = utcnow()
    db.commit()
    logger.info("Arquivo %s processado", file_id)
    return "ready"


def _delete_quietly(storage: StorageService, keys: list[str]) -> None:
    if not keys:
        return
    try:
        storage.delete_many(keys)
    except Exception:
        logger.exception("Falha ao apagar arquivos gerados: %s", keys)
