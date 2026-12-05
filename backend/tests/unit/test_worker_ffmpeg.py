"""Worker de ponta a ponta com FFmpeg/ffprobe de verdade (#72).

Fila em memória → `Worker` → `processing_service` → services da #73 e da #74 →
`LocalStorageService` → banco. Nada é trocado por falso, exceto a fila (em memória) e o
banco (SQLite). As mídias são geradas na hora com `ffmpeg -f lavfi`; sem FFmpeg/ffprobe
instalados, os testes são pulados (o CI instala). Para rodá-los sem instalar o FFmpeg,
ver "Testes com FFmpeg pelo Docker" no `backend/README.md`.
"""

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import MediaObject
from app.services.processing import ffmpeg
from app.services.queue import InMemoryQueueService
from app.services.storage.local import LocalStorageService
from app.worker.runner import Worker, install_signal_handlers

pytestmark = [
    pytest.mark.ffmpeg,
    pytest.mark.skipif(
        shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
        reason="FFmpeg/ffprobe não instalados: testes do worker com FFmpeg pulados",
    ),
]

SETTINGS = Settings(_env_file=None, video_max_duration_seconds=600)
MIME_TYPES = {"mp4": "video/mp4", "avi": "video/x-msvideo", "mp3": "audio/mpeg"}


def _ffmpeg(*args: str) -> None:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args]
    subprocess.run(cmd, check=True, capture_output=True, timeout=180)


def _make_video(path: Path, width: int, height: int, *, duration: float = 1, **codec) -> Path:
    video_codec = codec.get("video_codec", "libx264")
    _ffmpeg(
        "-f", "lavfi", "-i", f"testsrc=size={width}x{height}:rate=10:duration={duration}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
        "-c:v", video_codec, "-pix_fmt", "yuv420p", "-preset", "ultrafast",
        "-c:a", codec.get("audio_codec", "aac"), "-shortest", str(path),
    )  # fmt: skip
    return path


def _make_audio_with_cover(path: Path, tmp_path: Path) -> Path:
    cover = tmp_path / "capa.jpg"
    Image.new("RGB", (640, 480), (200, 30, 30)).save(cover, "JPEG")
    _ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-i", str(cover), "-map", "0:a", "-map", "1:v", "-c:v", "copy",
        "-disposition:v:0", "attached_pic", "-c:a", "libmp3lame", str(path),
    )  # fmt: skip
    return path


def _probe(path: Path) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(path)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return json.loads(result.stdout)


@pytest.fixture
def storage(tmp_path) -> LocalStorageService:
    return LocalStorageService(tmp_path / "media", csrf_secret="x" * 40)


@pytest.fixture
def queue() -> InMemoryQueueService:
    return InMemoryQueueService()


@pytest.fixture
def worker(queue, storage, engine) -> Worker:
    return Worker(queue, storage, lambda: Session(engine), SETTINGS, wait_seconds=0)


@pytest.fixture
def enqueue(media_factory, user_factory, storage, queue):
    """Grava o original no storage, cria o arquivo `queued` e publica a mensagem."""

    def create(source: Path, media_type: str) -> MediaObject:
        owner = user_factory()
        file_id = uuid4()
        extension = source.suffix.lstrip(".")
        key = f"users/{owner.id}/{media_type}s/{file_id}/original.{extension}"
        storage.upload_file(key, source, MIME_TYPES.get(extension, "application/octet-stream"))
        media = media_factory(
            owner,
            id=file_id,
            media_type=media_type,
            status="queued",
            extension=extension,
            mime_type=MIME_TYPES.get(extension, "application/octet-stream"),
            name=source.name,
            original_filename=source.name,
            size_bytes=source.stat().st_size,
            storage_key=key,
        )
        queue.publish({"file_id": str(file_id), "media_type": media_type})
        return media

    return create


def _reload(db_session: Session, media_id) -> MediaObject:
    db_session.expire_all()
    return db_session.get(MediaObject, media_id)


def _pending(queue: InMemoryQueueService) -> int:
    return len(queue.receive(max_messages=10, wait_seconds=0))


def test_compatible_video_reaches_ready_with_real_variants(
    tmp_path, worker, queue, storage, enqueue, db_session
):
    media = enqueue(_make_video(tmp_path / "clip.mp4", 1280, 720), "video")

    assert worker.run_once() is True

    media = _reload(db_session, media.id)
    assert media.status == "ready", media.error_code
    assert media.video.width == 1280 and media.video.height == 720
    assert media.video.video_codec == "h264"
    variants = {variant.label: variant for variant in media.variants}
    assert set(variants) == {"720p", "480p"}
    assert variants["720p"].is_original
    assert variants["720p"].storage_key == media.storage_key
    stream = _probe(storage.media_root / variants["480p"].storage_key)["streams"][0]
    assert (stream["codec_name"], stream["width"], stream["height"]) == ("h264", 854, 480)
    with Image.open(storage.media_root / media.thumbnail_key) as thumbnail:
        assert thumbnail.format == "JPEG"
        assert thumbnail.width == 320
    assert _pending(queue) == 0


def test_incompatible_video_is_transcoded(tmp_path, worker, storage, enqueue, db_session):
    source = _make_video(tmp_path / "clip.avi", 640, 360, video_codec="mpeg4", audio_codec="mp3")
    media = enqueue(source, "video")

    worker.run_once()

    media = _reload(db_session, media.id)
    assert media.status == "ready", media.error_code
    [variant] = media.variants
    assert (variant.label, variant.is_original) == ("360p", False)
    assert variant.storage_key.endswith("/360p.mp4")
    stream = _probe(storage.media_root / variant.storage_key)["streams"][0]
    assert stream["codec_name"] == "h264"


def test_audio_with_cover_reaches_ready(tmp_path, worker, storage, enqueue, db_session):
    media = enqueue(_make_audio_with_cover(tmp_path / "musica.mp3", tmp_path), "audio")

    worker.run_once()

    media = _reload(db_session, media.id)
    assert media.status == "ready", media.error_code
    assert media.audio.codec == "mp3"
    assert media.audio.duration_seconds == pytest.approx(1.0, abs=0.1)
    assert (storage.media_root / media.thumbnail_key).is_file()


def test_corrupted_video_fails_and_message_is_deleted(tmp_path, worker, queue, enqueue, db_session):
    source = tmp_path / "quebrado.mp4"
    source.write_bytes(b"\x00\x00\x00\x18ftypmp42" + os.urandom(2048))
    media = enqueue(source, "video")

    worker.run_once()

    media = _reload(db_session, media.id)
    assert (media.status, media.error_code) == ("failed", "INVALID_MEDIA")
    assert _pending(queue) == 0


def test_sigterm_during_transcoding_returns_the_message(
    tmp_path, worker, queue, storage, enqueue, db_session, monkeypatch
):
    media = enqueue(_make_video(tmp_path / "longo.mp4", 1920, 1080, duration=120), "video")
    real_run = ffmpeg.run
    transcode_started = []
    timers = []

    def run_and_receive_sigterm(args, **kwargs):
        # O ASG encerra a instância 0,3 s depois de a transcodificação começar. Só na
        # transcodificação (-filter_complex): a miniatura também passa por ffmpeg.run
        if "-filter_complex" in args and not timers:
            transcode_started.append(time.monotonic())
            timers.append(threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGTERM)))
            timers[0].start()
        return real_run(args, **kwargs)

    monkeypatch.setattr(ffmpeg, "run", run_and_receive_sigterm)
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    install_signal_handlers(worker)
    try:
        worker.run()
        stopped = time.monotonic()
    finally:
        # Nenhum SIGTERM pode sobrar para depois de restaurar o tratamento padrão
        for timer in timers:
            timer.cancel()
            timer.join()
        for sig, handler in previous.items():
            signal.signal(sig, handler)

    assert transcode_started, "a transcodificação não chegou a começar"
    assert worker.stop.is_set()
    # O FFmpeg foi encerrado junto, sem terminar a transcodificação
    assert stopped - transcode_started[0] < 5
    assert _reload(db_session, media.id).status == "processing"
    # Devolvida com visibilidade 0: um novo receive a pega na hora
    [message] = queue.receive(max_messages=1, wait_seconds=0)
    assert message.body["file_id"] == str(media.id)
    assert message.receive_count == 2
    prefix = storage.media_root / f"users/{media.owner_id}/videos/{media.id}"
    assert not (prefix / "720p.mp4").exists()
    assert not (prefix / "480p.mp4").exists()
