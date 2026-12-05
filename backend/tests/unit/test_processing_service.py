"""processing_service: o job de vídeo e áudio que o worker executa (ARQ §5.10, #72).

O storage é o `LocalStorageService` de verdade, gravando em `tmp_path`. O FFmpeg não é
usado: os processadores da #73 e da #74 são trocados por funções falsas, injetadas em
`process_job`, que geram arquivos pequenos e devolvem o mesmo tipo de resultado.
O teste de ponta a ponta com o FFmpeg real fica em `test_worker_ffmpeg.py`.
"""

from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import InvalidMediaError, MediaProcessingError, VideoTooLongError
from app.models import AudioMetadata, MediaObject, MediaVariant, VideoMetadata
from app.services import processing_service
from app.services.processing.audio import AudioProperties, AudioResult
from app.services.processing.video import VideoProperties, VideoResult, VideoVariant
from app.services.storage.local import LocalStorageService

ORIGINAL = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
SETTINGS = Settings(_env_file=None, video_max_duration_seconds=600)


class FakeVideoProcessor:
    """Simula a #73 para um MP4 1920x1080 compatível: 1080p = original, 720p e 480p."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[dict] = []

    def __call__(self, input_path, output_dir, *, max_duration_seconds):
        input_path, output_dir = Path(input_path), Path(output_dir)
        self.calls.append(
            {
                "input": input_path.read_bytes(),
                "output_dir": output_dir,
                "max_duration_seconds": max_duration_seconds,
            }
        )
        if self.error is not None:
            raise self.error
        output_dir.mkdir(parents=True, exist_ok=True)
        thumbnail = output_dir / "thumb.jpg"
        thumbnail.write_bytes(b"jpeg-thumb")
        variants = [VideoVariant("1080p", 1920, 1080, input_path, len(ORIGINAL), True)]
        for label, width, height in (("720p", 1280, 720), ("480p", 854, 480)):
            path = output_dir / f"{label}.mp4"
            path.write_bytes(f"mp4-{label}".encode())
            variants.append(VideoVariant(label, width, height, path, path.stat().st_size, False))
        properties = VideoProperties(
            duration_seconds=12.5,
            width=1920,
            height=1080,
            fps=30.0,
            video_codec="h264",
            audio_codec="aac",
            bitrate=4_000_000,
            container="mp4",
        )
        return VideoResult(properties, thumbnail, tuple(variants), "1080p")


class FakeAudioProcessor:
    def __init__(self, *, with_cover: bool = True, error: Exception | None = None) -> None:
        self.with_cover = with_cover
        self.error = error
        self.calls = 0

    def __call__(self, input_path, output_dir):
        self.calls += 1
        if self.error is not None:
            raise self.error
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        thumbnail = None
        if self.with_cover:
            thumbnail = output_dir / "thumb.jpg"
            thumbnail.write_bytes(b"jpeg-cover")
        properties = AudioProperties(
            duration_seconds=180.0, bitrate=192_000, sample_rate=44_100, channels=2, codec="mp3"
        )
        return AudioResult(properties, thumbnail)


@pytest.fixture
def storage(tmp_path) -> LocalStorageService:
    return LocalStorageService(tmp_path / "media", csrf_secret="x" * 40)


@pytest.fixture
def queued_media(media_factory, user_factory, storage):
    """Cria um arquivo `queued` com o original já no storage."""

    def create(media_type: str = "video") -> MediaObject:
        owner = user_factory()
        file_id = uuid4()
        extension = "mp4" if media_type == "video" else "mp3"
        mime_type = "video/mp4" if media_type == "video" else "audio/mpeg"
        storage_key = f"users/{owner.id}/{media_type}s/{file_id}/original.{extension}"
        storage.upload_fileobj(storage_key, BytesIO(ORIGINAL), mime_type)
        return media_factory(
            owner,
            id=file_id,
            media_type=media_type,
            status="queued",
            extension=extension,
            mime_type=mime_type,
            name=f"clip.{extension}",
            original_filename=f"clip.{extension}",
            size_bytes=len(ORIGINAL),
            storage_key=storage_key,
        )

    return create


def run_job(db_session, storage, media_id, *, video=None, audio=None):
    return processing_service.process_job(
        db_session,
        storage,
        media_id,
        SETTINGS,
        video_processor=video or FakeVideoProcessor(),
        audio_processor=audio or FakeAudioProcessor(),
    )


def reload(db_session: Session, media_id) -> MediaObject | None:
    db_session.expire_all()
    return db_session.get(MediaObject, media_id)


def stored(storage: LocalStorageService, key: str) -> bytes | None:
    path = storage.media_root / key
    return path.read_bytes() if path.is_file() else None


def variant_count(db_session: Session, media_id) -> int:
    return db_session.scalar(
        select(func.count()).select_from(MediaVariant).where(MediaVariant.media_id == media_id)
    )


# --- vídeo e áudio chegam a ready ---------------------------------------------------


def test_video_job_reaches_ready_with_metadata_thumbnail_and_variants(
    db_session, storage, queued_media
):
    media = queued_media("video")
    video = FakeVideoProcessor()

    result = run_job(db_session, storage, media.id, video=video)

    assert result == "ready"
    media = reload(db_session, media.id)
    assert media.status == "ready"
    assert media.processed_at is not None
    assert media.error_code is None
    assert media.attempts == 1
    prefix = f"users/{media.owner_id}/videos/{media.id}"
    assert media.thumbnail_key == f"{prefix}/thumb.jpg"
    assert stored(storage, media.thumbnail_key) == b"jpeg-thumb"
    assert media.video.duration_seconds == 12.5
    assert (media.video.width, media.video.height) == (1920, 1080)
    assert (media.video.video_codec, media.video.audio_codec) == ("h264", "aac")
    assert media.video.container == "mp4"

    variants = {variant.label: variant for variant in media.variants}
    assert set(variants) == {"1080p", "720p", "480p"}
    assert variants["1080p"].is_original
    assert variants["1080p"].storage_key == media.storage_key
    assert variants["720p"].storage_key == f"{prefix}/720p.mp4"
    assert (variants["720p"].width, variants["720p"].height) == (1280, 720)
    assert stored(storage, f"{prefix}/720p.mp4") == b"mp4-720p"
    assert stored(storage, f"{prefix}/480p.mp4") == b"mp4-480p"
    assert variants["480p"].size_bytes == len(b"mp4-480p")
    # O processador recebeu o original baixado e o limite configurado
    assert video.calls[0]["input"] == ORIGINAL
    assert video.calls[0]["max_duration_seconds"] == 600


def test_audio_job_reaches_ready_with_metadata_and_cover(db_session, storage, queued_media):
    media = queued_media("audio")

    result = run_job(db_session, storage, media.id)

    assert result == "ready"
    media = reload(db_session, media.id)
    assert media.status == "ready"
    assert media.processed_at is not None
    assert media.thumbnail_key == f"users/{media.owner_id}/audios/{media.id}/thumb.jpg"
    assert stored(storage, media.thumbnail_key) == b"jpeg-cover"
    assert media.audio.duration_seconds == 180.0
    assert (media.audio.sample_rate, media.audio.channels) == (44_100, 2)
    assert media.audio.codec == "mp3"
    assert media.variants == []


def test_audio_without_cover_has_no_thumbnail(db_session, storage, queued_media):
    media = queued_media("audio")

    result = run_job(db_session, storage, media.id, audio=FakeAudioProcessor(with_cover=False))

    assert result == "ready"
    media = reload(db_session, media.id)
    assert media.status == "ready"
    assert media.thumbnail_key is None


def test_temporary_files_are_removed_after_the_job(db_session, storage, queued_media):
    media = queued_media("video")
    video = FakeVideoProcessor()

    run_job(db_session, storage, media.id, video=video)

    assert not video.calls[0]["output_dir"].exists()


# --- idempotência --------------------------------------------------------------------


def test_repeated_job_does_not_duplicate_variants(db_session, storage, queued_media):
    media = queued_media("video")
    run_job(db_session, storage, media.id)

    # Entrega repetida enquanto o arquivo ainda constava como processing (outro worker)
    media = reload(db_session, media.id)
    media.status = "processing"
    db_session.commit()
    result = run_job(db_session, storage, media.id)

    assert result == "ready"
    media = reload(db_session, media.id)
    assert media.status == "ready"
    assert media.attempts == 2
    assert variant_count(db_session, media.id) == 3
    assert db_session.scalar(select(func.count()).select_from(VideoMetadata)) == 1


@pytest.mark.parametrize("status", ["ready", "failed", "pending_upload"])
def test_job_for_file_not_waiting_processing_is_skipped(db_session, storage, queued_media, status):
    media = queued_media("video")
    media.status = status
    db_session.commit()
    video = FakeVideoProcessor()

    result = run_job(db_session, storage, media.id, video=video)

    assert result == "skipped"
    assert video.calls == []
    media = reload(db_session, media.id)
    assert media.status == status
    assert media.attempts == 0


def test_job_for_missing_file_is_skipped(db_session, storage):
    video = FakeVideoProcessor()

    assert run_job(db_session, storage, uuid4(), video=video) == "skipped"
    assert video.calls == []


# --- erros ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "code"),
    [(InvalidMediaError(), "INVALID_MEDIA"), (VideoTooLongError(), "VIDEO_TOO_LONG")],
)
def test_permanent_error_marks_failed_without_results(
    db_session, storage, queued_media, error, code
):
    media = queued_media("video")

    result = run_job(db_session, storage, media.id, video=FakeVideoProcessor(error=error))

    assert result == "failed"
    media = reload(db_session, media.id)
    assert media.status == "failed"
    assert media.error_code == code
    assert media.attempts == 1
    assert media.thumbnail_key is None
    assert media.variants == []
    assert media.video is None


def test_invalid_audio_marks_failed(db_session, storage, queued_media):
    media = queued_media("audio")

    result = run_job(
        db_session, storage, media.id, audio=FakeAudioProcessor(error=InvalidMediaError())
    )

    assert result == "failed"
    media = reload(db_session, media.id)
    assert (media.status, media.error_code) == ("failed", "INVALID_MEDIA")
    assert db_session.scalar(select(func.count()).select_from(AudioMetadata)) == 0


def test_transient_error_propagates_and_job_can_be_retried(db_session, storage, queued_media):
    media = queued_media("video")

    with pytest.raises(MediaProcessingError):
        run_job(db_session, storage, media.id, video=FakeVideoProcessor(MediaProcessingError()))

    media = reload(db_session, media.id)
    assert media.status == "processing"
    assert media.attempts == 1
    assert media.error_code is None

    assert run_job(db_session, storage, media.id) == "ready"
    media = reload(db_session, media.id)
    assert media.status == "ready"
    assert media.attempts == 2


def test_file_deleted_during_processing_discards_results(db_session, engine, storage, queued_media):
    media = queued_media("video")
    media_id, owner_id = media.id, media.owner_id

    class DeletingProcessor(FakeVideoProcessor):
        """Gera as versões e, nesse meio-tempo, o usuário exclui o arquivo."""

        def __call__(self, input_path, output_dir, *, max_duration_seconds):
            result = super().__call__(
                input_path, output_dir, max_duration_seconds=max_duration_seconds
            )
            with Session(engine) as other:
                other.delete(other.get(MediaObject, media_id))
                other.commit()
            return result

    result = run_job(db_session, storage, media_id, video=DeletingProcessor())

    assert result == "skipped"
    assert reload(db_session, media_id) is None
    prefix = f"users/{owner_id}/videos/{media_id}"
    assert stored(storage, f"{prefix}/thumb.jpg") is None
    assert stored(storage, f"{prefix}/720p.mp4") is None
    assert stored(storage, f"{prefix}/480p.mp4") is None
    assert variant_count(db_session, media_id) == 0


# --- mark_failed (3º recebimento com erro transitório) -------------------------------


def test_mark_failed_sets_processing_error(db_session, storage, queued_media):
    media = queued_media("video")
    media.status = "processing"
    db_session.commit()

    assert processing_service.mark_failed(db_session, media.id, "PROCESSING_ERROR") is True

    media = reload(db_session, media.id)
    assert (media.status, media.error_code) == ("failed", "PROCESSING_ERROR")


def test_mark_failed_does_not_touch_ready_or_missing_files(db_session, storage, queued_media):
    media = queued_media("video")
    media.status = "ready"
    db_session.commit()

    assert processing_service.mark_failed(db_session, media.id, "PROCESSING_ERROR") is False
    assert processing_service.mark_failed(db_session, uuid4(), "PROCESSING_ERROR") is False
    assert reload(db_session, media.id).status == "ready"


def test_job_finished_by_another_worker_keeps_its_files(db_session, engine, storage, queued_media):
    media = queued_media("video")
    media_id, owner_id = media.id, media.owner_id

    class ConcurrentProcessor(FakeVideoProcessor):
        """Entrega repetida: outro worker conclui o mesmo arquivo enquanto este processa."""

        def __call__(self, input_path, output_dir, *, max_duration_seconds):
            result = super().__call__(
                input_path, output_dir, max_duration_seconds=max_duration_seconds
            )
            with Session(engine) as other:
                other.get(MediaObject, media_id).status = "ready"
                other.commit()
            return result

    result = run_job(db_session, storage, media_id, video=ConcurrentProcessor())

    assert result == "skipped"
    assert reload(db_session, media_id).status == "ready"
    # As chaves são determinísticas: os arquivos são os mesmos do outro worker
    assert stored(storage, f"users/{owner_id}/videos/{media_id}/720p.mp4") == b"mp4-720p"
