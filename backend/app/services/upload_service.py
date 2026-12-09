"""Three-step media upload workflow (ARQ §5.5, ADR-022 and ADR-024)."""

import logging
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
    UnsupportedFileError,
    UploadMissingError,
    UploadNotPendingError,
)
from app.core.text import build_file_search_text
from app.models import ImageMetadata, MediaObject, User
from app.schemas.file import FileDetail, UploadForm, UploadInit, UploadTicket, media_type_for
from app.services import quota_service
from app.services.file_service import file_detail, get_owned_file
from app.services.media_types import DetectedMedia, detect_media_type, validate_declared_format
from app.services.processing.images import process_image
from app.services.queue import QueueService
from app.services.storage import StorageService
from app.services.storage.keys import staging_upload_key

DIRECTORY_FOR_MEDIA_TYPE = {"image": "images", "audio": "audios", "video": "videos"}
logger = logging.getLogger(__name__)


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
        search_text=build_file_search_text(payload.filename),
    )
    try:
        quota_service.reserve(
            db, user.id, payload.size_bytes, quota_bytes=settings.user_quota_bytes
        )
        db.add(media)
        db.flush()
        upload = storage.create_upload(
            staging_upload_key(key),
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
            select(MediaObject)
            .where(
                MediaObject.owner_id == user.id,
                MediaObject.status == "pending_upload",
                MediaObject.created_at < cutoff,
            )
            .order_by(MediaObject.id)
            .with_for_update()
        )
    )
    if not expired:
        return

    try:
        for media in expired:
            storage.delete_many([media.storage_key, staging_upload_key(media.storage_key)])
            quota_service.release(db, user.id, media.size_bytes)
            db.delete(media)
        db.commit()
    finally:
        if db.in_transaction():
            db.rollback()


def complete_upload(
    db: Session,
    storage: StorageService,
    queue: QueueService,
    user: User,
    file_id: UUID,
    settings: Settings,
) -> UploadCompletion:
    """Validate ownership, pending state, storage size and file signature.

    A content mismatch removes the object and record and refunds the whole reservation.
    A valid image is processed immediately; audio and video are marked queued and
    published to the processing queue after the database commit.
    """
    media = get_owned_file(db, user.id, file_id, for_update=True)
    if media.status != "pending_upload":
        raise UploadNotPendingError()

    staging_key = staging_upload_key(media.storage_key)
    staged = storage.head(staging_key)
    if staged is not None:
        if not 0 < staged.size_bytes <= media.size_bytes:
            raise UploadMissingError()
        storage.copy(staging_key, media.storage_key)

    # O original pode existir sem a cópia temporária em uploads iniciados pela versão anterior.
    # Valide a cópia definitiva, pois outro POST pode ter substituído a temporária.
    object_info = storage.head(media.storage_key)
    if object_info is None or not 0 < object_info.size_bytes <= media.size_bytes:
        raise UploadMissingError()

    content_prefix = storage.read_range(media.storage_key, 0, 63)
    try:
        detected = detect_media_type(media.original_filename, media.mime_type, content_prefix)
    except UnsupportedFileError:
        if media.mime_type != "image/svg+xml":
            _discard_invalid_upload(db, storage, media)
            raise
        # The SVG root may be beyond the signature prefix; process_image validates the full XML.
        detected = DetectedMedia(
            media_type=media.media_type,
            mime_type=media.mime_type,
            extension=media.extension,
        )

    actual_size = object_info.size_bytes
    if actual_size < media.size_bytes:
        quota_service.release(db, media.owner_id, media.size_bytes - actual_size)
    media.size_bytes = actual_size
    media.extension = detected.extension
    media.mime_type = detected.mime_type

    if detected.media_type == "image":
        _process_uploaded_image(db, storage, media)
        db.commit()
        if staged is not None:
            _cleanup_completed_staging(storage, staging_key)
        return UploadCompletion(status_code=200, file=file_detail(media, storage))

    media.status = "queued"
    db.commit()
    if staged is not None:
        _cleanup_completed_staging(storage, staging_key)
    queue.publish(
        {
            "file_id": str(media.id),
            "media_type": media.media_type,
            "requested_at": utcnow().isoformat(),
        }
    )
    return UploadCompletion(status_code=202, file=file_detail(media, storage))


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
    keys = [media.storage_key, staging_upload_key(media.storage_key)]
    if media.thumbnail_key:
        keys.append(media.thumbnail_key)
    storage.delete_many(keys)
    quota_service.release(db, media.owner_id, media.size_bytes)
    db.delete(media)
    db.commit()


def _cleanup_completed_staging(storage: StorageService, key: str) -> None:
    try:
        storage.delete(key)
    except Exception:
        # A conclusão já foi gravada. No S3, o lifecycle também expira a cópia temporária.
        logger.exception("Falha ao remover a cópia temporária de um upload concluído")
