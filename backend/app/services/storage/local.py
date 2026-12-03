import hashlib
import hmac
import json
import mimetypes
import shutil
import time
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from urllib.parse import quote

from fastapi import UploadFile

from app.services.storage.base import ObjectInfo, StorageService, UploadForm, read_image


def _upload_signature(
    key: str, content_type: str, max_bytes: str, expires: str, secret: str
) -> str:
    payload = json.dumps(
        [key, content_type, max_bytes, expires], ensure_ascii=True, separators=(",", ":")
    ).encode()
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


def verify_local_upload(
    key: str,
    content_type: str,
    max_bytes: str,
    expires: str,
    signature: str,
    secret: str,
) -> bool:
    """Validate a local upload ticket and reject expired or malformed fields."""
    try:
        byte_limit = int(max_bytes)
        expiration = int(expires)
    except ValueError:
        return False
    if byte_limit < 1 or expiration <= int(time.time()):
        return False
    expected = _upload_signature(key, content_type, max_bytes, expires, secret)
    return hmac.compare_digest(signature, expected)


class LocalStorageService(StorageService):
    """Filesystem storage and HMAC-backed upload forms for development and tests."""

    def __init__(self, media_root: Path | None = None, *, csrf_secret: str) -> None:
        self.media_root = (media_root or Path(__file__).resolve().parents[3] / "media").resolve()
        self.media_root.mkdir(parents=True, exist_ok=True)
        self.csrf_secret = csrf_secret

    def create_upload(
        self, key: str, content_type: str, max_bytes: int, expires_in: int
    ) -> UploadForm:
        if max_bytes < 1 or expires_in < 1:
            raise ValueError("upload size and expiration must be positive")
        expires = str(int(time.time()) + expires_in)
        limit = str(max_bytes)
        fields = {
            "key": key,
            "content_type": content_type,
            "max_bytes": limit,
            "expires": expires,
        }
        fields["signature"] = _upload_signature(key, content_type, limit, expires, self.csrf_secret)
        return UploadForm(url="/api/files/_local-upload", fields=fields)

    def head(self, key: str) -> ObjectInfo | None:
        path = self._path_for(key)
        if not path.is_file():
            return None
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return ObjectInfo(path.stat().st_size, content_type)

    def copy(self, source_key: str, destination_key: str) -> None:
        self.download_to(source_key, self._path_for(destination_key))

    def read_range(self, key: str, start: int, end: int) -> bytes:
        self._validate_range(start, end)
        with self._path_for(key).open("rb") as file:
            file.seek(start)
            return file.read(end - start + 1)

    def download_to(self, key: str, path: Path) -> None:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._path_for(key), destination)

    def upload_file(self, key: str, path: Path, content_type: str) -> None:
        with Path(path).open("rb") as file:
            self.upload_fileobj(key, file, content_type)

    def upload_fileobj(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        destination = self._path_for(key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("wb") as target:
            shutil.copyfileobj(fileobj, target)

    def upload(self, key: str, file: UploadFile) -> None:
        content, extension = read_image(file.file)
        content_types = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
        from io import BytesIO

        self.upload_fileobj(key, BytesIO(content), content_types[extension])

    def delete(self, key: str) -> None:
        self._path_for(key).unlink(missing_ok=True)

    def delete_many(self, keys: Sequence[str]) -> None:
        for key in keys:
            self.delete(key)

    def get_url(self, key: str, *, download_name: str | None = None, expires_in: int = 3600) -> str:
        url = f"/api/media/{quote(key, safe='/')}"
        return f"{url}?download=1" if download_name is not None else url

    def path_for_read(self, key: str) -> Path | None:
        path = self._path_for(key)
        return path if path.is_file() else None

    def _path_for(self, key: str) -> Path:
        relative = PurePosixPath(key)
        if (
            "\\" in key
            or ":" in key
            or relative.is_absolute()
            or not relative.parts
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            raise ValueError("invalid storage key")
        path = self.media_root.joinpath(*relative.parts).resolve()
        if not path.is_relative_to(self.media_root):
            raise ValueError("storage key escapes media directory")
        return path

    @staticmethod
    def _validate_range(start: int, end: int) -> None:
        if start < 0 or end < start:
            raise ValueError("invalid byte range")
