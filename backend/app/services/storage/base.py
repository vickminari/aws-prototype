from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from fastapi import UploadFile

MAX_IMAGE_BYTES = 2 * 1024 * 1024
IMAGE_SIGNATURES = {
    "jpeg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "webp": (b"RIFF",),
}


@dataclass(frozen=True)
class UploadForm:
    url: str
    fields: dict[str, str]


@dataclass(frozen=True)
class ObjectInfo:
    size_bytes: int
    content_type: str


def read_image(file: BinaryIO) -> tuple[bytes, str]:
    """Read and validate a profile image using its binary signature."""
    position = file.tell()
    try:
        content = file.read(MAX_IMAGE_BYTES + 1)
    finally:
        file.seek(position)

    if len(content) > MAX_IMAGE_BYTES:
        raise ValueError("image too large")

    if content.startswith(IMAGE_SIGNATURES["jpeg"]):
        extension = "jpg"
    elif content.startswith(IMAGE_SIGNATURES["png"]):
        extension = "png"
    elif content.startswith(IMAGE_SIGNATURES["webp"]) and content[8:12] == b"WEBP":
        extension = "webp"
    else:
        raise ValueError("invalid image signature")
    return content, extension


class StorageService(ABC):
    """Storage interface shared by the API and background workers."""

    @abstractmethod
    def create_upload(
        self, key: str, content_type: str, max_bytes: int, expires_in: int
    ) -> UploadForm:
        """Create a form that permits uploading one object under a bounded size."""

    @abstractmethod
    def head(self, key: str) -> ObjectInfo | None:
        """Return object size and type, or ``None`` if it does not exist."""

    @abstractmethod
    def copy(self, source_key: str, destination_key: str) -> None:
        """Snapshot an uploaded object at the permanent key before validation."""

    @abstractmethod
    def read_range(self, key: str, start: int, end: int) -> bytes:
        """Read an inclusive byte range from an object."""

    @abstractmethod
    def download_to(self, key: str, path: Path) -> None:
        """Download an object to a local path."""

    @abstractmethod
    def upload_file(self, key: str, path: Path, content_type: str) -> None:
        """Upload a local file."""

    @abstractmethod
    def upload_fileobj(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        """Upload a file-like object, used by profile images."""

    @abstractmethod
    def upload(self, key: str, file: UploadFile) -> None:
        """Validate and store a profile image upload."""

    @abstractmethod
    def delete(self, key: str) -> None:
        """Delete one object; missing objects are ignored."""

    @abstractmethod
    def delete_many(self, keys: Sequence[str]) -> None:
        """Delete multiple objects."""

    @abstractmethod
    def get_url(self, key: str, *, download_name: str | None = None, expires_in: int = 3600) -> str:
        """Return a temporary URL for inline viewing or downloading."""
