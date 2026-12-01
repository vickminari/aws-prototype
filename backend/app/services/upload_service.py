"""Three-step media upload workflow (ARQ §5.5, ADR-022 and ADR-024)."""

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import utcnow
from app.core.exceptions import (
    FileTooLargeError,
    InvalidMediaError,
    NotFoundError,
    UnsupportedFileError,
    UploadMissingError,
    UploadNotPendingError,
)
from app.models import ImageMetadata, MediaObject, User
from app.schemas.file import FileDetail, UploadForm, UploadInit, UploadTicket, media_type_for
from app.services import quota_service
from app.services.media_types import detect_media_type, validate_declared_format
from app.services.processing.images import process_image
from app.services.queue.memory import MemoryQueue
from app.services.storage import StorageService

DIRECTORY_FOR_MEDIA_TYPE = {"image": "images", "audio": "audios", "video": "videos"}


@dataclass(frozen=True)
class UploadCompletion:
    """HTTP response for a completed upload."""

    status_code: int
    file: FileDetail


def init_upload(
    db: Session,
    storage: StorageService,
    user: User,
    payload: UploadInit,
    settings: Settings,
) -> UploadTicket:
    """Create a pending upload after removing stale records and validating the declaration.

    The storage ticket is restricted to the generated key, declared MIME type, and
    requested byte count. The quota reservation and pending record commit together.
    """
    cleanup_abandoned_uploads(db, storage, user, settings)
    if payload.size_bytes > settings.max_upload_bytes:
        raise FileTooLargeError()
    extension = validate_declared_format(payload.filename, payload.content_type)
    media_type = media_type_for(payload.content_type)
    file_id = uuid4()
    key = f"users/{user.id}/{DIRECTORY_FOR_MEDIA_TYPE[media_type]}/{file_id}/original.{extension}"
    media = MediaObject(
        id=file_id,
        owner_id=user.id,
        media_type=media_type,
        name=payload.filename,
        original_filename=payload.filename,
        extension=extension,
        mime_type=payload.content_type,
        size_bytes=payload.size_bytes,
        storage_key=key,
        status="pending_upload",
    )
    try:
        quota_service.reserve(
            db, user.id, payload.size_bytes, quota_bytes=settings.user_quota_bytes
        )
        db.add(media)
        db.flush()
        upload = storage.create_upload(
            key,
            payload.content_type,
            payload.size_bytes,
            expires_in=settings.upload_url_expire_seconds,
        )
        db.commit()
    finally:
        if db.in_transaction():
            db.rollback()

    return UploadTicket(
        file_id=file_id,
        upload=UploadForm(url=upload.url, fields=upload.fields),
        expires_in=settings.upload_url_expire_seconds,
    )


def cleanup_abandoned_uploads(
    db: Session, storage: StorageService, user: User, settings: Settings
) -> None:
    """Delete this user's pending uploads older than the configured TTL and refund quota."""
    cutoff = utcnow() - timedelta(minutes=settings.pending_upload_ttl_minutes)
    expired = list(
        db.scalars(
            select(MediaObject).where(
                MediaObject.owner_id == user.id,
                MediaObject.status == "pending_upload",
                MediaObject.created_at < cutoff,
            )
        )
    )
    if not expired:
        return

    try:
        for media in expired:
            storage.delete(media.storage_key)
            quota_service.release(db, user.id, media.size_bytes)
            db.delete(media)
        db.commit()
    finally:
        if db.in_transaction():
            db.rollback()


def complete_upload(
    db: Session,
    storage: StorageService,
    queue: MemoryQueue,
    user: User,
    file_id: UUID,
    settings: Settings,
) -> UploadCompletion:
    """Validate ownership, pending state, storage size and file signature.

    A content mismatch removes the object and record and refunds the whole reservation.
    A valid image is processed immediately; audio and video are marked queued and
    published to the memory queue after the database commit.
    """
    media = db.scalar(
        select(MediaObject).where(
            MediaObject.id == file_id,
            MediaObject.owner_id == user.id,
        )
    )
    if media is None:
        raise NotFoundError("Arquivo não encontrado")
    if media.status != "pending_upload":
        raise UploadNotPendingError()

    object_info = storage.head(media.storage_key)
    if object_info is None or object_info.size_bytes > media.size_bytes:
        raise UploadMissingError()

    content_prefix = storage.read_range(media.storage_key, 0, 63)
    try:
        detected = detect_media_type(media.original_filename, media.mime_type, content_prefix)
    except UnsupportedFileError:
        _discard_invalid_upload(db, storage, media)
        raise

    actual_size = object_info.size_bytes
    if actual_size < media.size_bytes:
        quota_service.release(db, media.owner_id, media.size_bytes - actual_size)
    media.size_bytes = actual_size
    media.extension = detected.extension
    media.mime_type = detected.mime_type

    if detected.media_type == "image":
        _process_uploaded_image(db, storage, media)
        db.commit()
        return UploadCompletion(status_code=200, file=_file_detail(media, storage))

    media.status = "queued"
    db.commit()
    queue.publish(
        {
            "file_id": str(media.id),
            "media_type": media.media_type,
            "requested_at": utcnow().isoformat(),
        }
    )
    return UploadCompletion(status_code=202, file=_file_detail(media, storage))


def _process_uploaded_image(db: Session, storage: StorageService, media: MediaObject) -> None:
    thumbnail_extension = "svg" if media.extension == "svg" else "webp"
    media.thumbnail_key = f"users/{media.owner_id}/images/{media.id}/thumb.{thumbnail_extension}"
    thumbnail_type = "image/svg+xml" if media.extension == "svg" else "image/webp"

    try:
        with TemporaryDirectory() as directory:
            original_path = Path(directory) / f"original.{media.extension}"
            thumbnail_path = Path(directory) / f"thumb.{thumbnail_extension}"
            storage.download_to(media.storage_key, original_path)
            properties = process_image(original_path, thumbnail_path)
            storage.upload_file(media.thumbnail_key, thumbnail_path, thumbnail_type)
    except InvalidMediaError:
        _discard_invalid_upload(db, storage, media)
        raise

    media.image = ImageMetadata(
        media_id=media.id,
        width=properties.width,
        height=properties.height,
        color_depth_bits=properties.color_depth_bits,
        dpi_x=properties.dpi_x,
        dpi_y=properties.dpi_y,
        format=properties.format,
        is_animated=properties.is_animated,
        exif=properties.exif,
        camera_make=properties.camera_make,
        camera_model=properties.camera_model,
        taken_at=properties.taken_at,
        exposure_time=properties.exposure_time,
        f_number=properties.f_number,
        iso=properties.iso,
        gps_lat=properties.gps_lat,
        gps_lon=properties.gps_lon,
    )
    media.status = "ready"
    media.processed_at = utcnow()


def _discard_invalid_upload(db: Session, storage: StorageService, media: MediaObject) -> None:
    storage.delete(media.storage_key)
    if media.thumbnail_key:
        storage.delete(media.thumbnail_key)
    quota_service.release(db, media.owner_id, media.size_bytes)
    db.delete(media)
    db.commit()


def _file_detail(media: MediaObject, storage: StorageService) -> FileDetail:
    duration = (
        media.video.duration_seconds
        if media.video is not None
        else media.audio.duration_seconds
        if media.audio is not None
        else None
    )
    return FileDetail(
        id=media.id,
        name=media.name,
        media_type=media.media_type,
        mime_type=media.mime_type,
        size_bytes=media.size_bytes,
        status=media.status,
        thumbnail_url=storage.get_url(media.thumbnail_key) if media.thumbnail_key else None,
        duration_seconds=duration,
        tags=[tag.name for tag in media.tags],
        created_at=media.created_at,
        original_filename=media.original_filename,
        description=media.description,
        genre=media.genre,
        error_code=media.error_code,
        updated_at=media.updated_at,
        processed_at=media.processed_at,
        view_url=storage.get_url(media.storage_key),
        download_url=storage.get_url(
            media.storage_key, download_name=media.original_filename
        ),
        image=media.image,
        video=media.video,
        audio=media.audio,
        variants=[],
        default_variant=None,
    )
