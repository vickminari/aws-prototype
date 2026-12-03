from pathlib import PurePosixPath
from typing import Literal
from uuid import UUID

MediaType = Literal["images", "audios", "videos"]
UPLOAD_STAGING_PREFIX = "users/_pending/"


def staging_upload_key(original_key: str) -> str:
    """Keep browser uploads separate from the permanent key served by the API."""
    return f"{UPLOAD_STAGING_PREFIX}{original_key.removeprefix('users/')}"


def original_upload_key(ticket_key: str) -> str:
    if ticket_key.startswith(UPLOAD_STAGING_PREFIX):
        return f"users/{ticket_key.removeprefix(UPLOAD_STAGING_PREFIX)}"
    return ticket_key


def build_media_key(
    owner_id: str | UUID,
    media_type: MediaType,
    file_id: str | UUID,
    filename: str,
) -> str:
    """Build a media-object key while keeping the filename within its object prefix."""
    if media_type not in {"images", "audios", "videos"}:
        raise ValueError("invalid media type")
    if (
        not filename
        or "\\" in filename
        or PurePosixPath(filename).name != filename
        or filename in {".", ".."}
    ):
        raise ValueError("invalid storage filename")
    return f"users/{owner_id}/{media_type}/{file_id}/{filename}"


def build_profile_image_key(owner_id: str | UUID, image_id: str | UUID, extension: str) -> str:
    """Build the key for a user's profile image."""
    if extension not in {"jpg", "png", "webp"}:
        raise ValueError("invalid profile image extension")
    return f"users/{owner_id}/profile/{image_id}.{extension}"
