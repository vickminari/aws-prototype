from app.core.config import Settings
from app.services.storage.base import ObjectInfo, StorageService, UploadForm
from app.services.storage.keys import build_media_key, build_profile_image_key
from app.services.storage.local import LocalStorageService
from app.services.storage.s3 import S3StorageService


def create_storage(settings: Settings) -> StorageService:
    if settings.storage_backend == "local":
        return LocalStorageService(csrf_secret=settings.csrf_secret)
    if settings.s3_bucket is None:
        raise ValueError("S3_BUCKET é obrigatório quando STORAGE_BACKEND=s3")
    return S3StorageService(
        settings.s3_bucket,
        settings.aws_region,
        endpoint_url=settings.aws_endpoint_url,
    )


__all__ = [
    "ObjectInfo",
    "StorageService",
    "UploadForm",
    "LocalStorageService",
    "S3StorageService",
    "build_media_key",
    "build_profile_image_key",
    "create_storage",
]
