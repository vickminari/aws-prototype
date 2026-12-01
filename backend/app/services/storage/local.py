import hashlib
import hmac
import shutil
import time
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import BinaryIO
from urllib.parse import quote

from fastapi import UploadFile

from app.services.storage.base import StorageService, read_image


class LocalStorageService(StorageService):
    """Local filesystem storage with signed forms that emulate S3 POST uploads."""

    def __init__(
        self, media_root: Path | None = None, secret: str = "local-upload-test-secret"
    ) -> None:
        self.media_root = media_root or Path(__file__).resolve().parents[3] / "media"
        self.secret = secret.encode("utf-8")
        self.media_root.mkdir(parents=True, exist_ok=True)

    def create_upload(
        self, key: str, content_type: str, max_bytes: int, expires_in: int
    ) -> dict[str, object]:
        expires = int(time.time()) + expires_in
        fields = {
            "key": key,
            "Content-Type": content_type,
            "max_bytes": str(max_bytes),
            "expires": str(expires),
        }
        fields["signature"] = self._sign(fields)
        return {"url": "/api/files/_local-upload", "fields": fields}

    def accept_local_upload(self, fields: Mapping[str, str], fileobj: BinaryIO) -> None:
        """Verify a local upload ticket and atomically store its bounded file stream."""
        key = fields.get("key", "")
        try:
            max_bytes = int(fields["max_bytes"])
            expires = int(fields["expires"])
        except (KeyError, ValueError) as exc:
            raise ValueError("Invalid local upload ticket") from exc
        signature = fields.get("signature", "")
        if (
            not key
            or max_bytes < 1
            or expires <= int(time.time())
            or not hmac.compare_digest(signature, self._sign(fields))
        ):
            raise ValueError("Invalid local upload ticket")

        destination = self._path_for_key(key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        size = 0
        try:
            with NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
                temporary_path = Path(temporary.name)
                while chunk := fileobj.read(64 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise OverflowError("Uploaded file exceeds ticket limit")
                    temporary.write(chunk)
            if size == 0:
                raise ValueError("Uploaded file must not be empty")
            temporary_path.replace(destination)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def head(self, key: str) -> dict[str, int | str] | None:
        path = self._path_for_key(key)
        if not path.is_file():
            return None
        return {"size_bytes": path.stat().st_size}

    def read_range(self, key: str, start: int, end: int) -> bytes:
        if start < 0 or end < start:
            raise ValueError("Invalid byte range")
        with self._path_for_key(key).open("rb") as stored:
            stored.seek(start)
            return stored.read(end - start + 1)

    def download_to(self, key: str, path: str | Path) -> None:
        shutil.copyfile(self._path_for_key(key), path)

    def upload_file(self, key: str, path: str | Path, content_type: str) -> None:
        destination = self._path_for_key(key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)

    def upload_fileobj(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        destination = self._path_for_key(key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("wb") as stored:
            shutil.copyfileobj(fileobj, stored)

    def upload(self, key: str, file: UploadFile) -> None:
        content, _ = read_image(file)
        from io import BytesIO

        self.upload_fileobj(key, BytesIO(content), file.content_type or "application/octet-stream")

    def delete(self, key: str) -> None:
        path = self._path_for_key(key)
        path.unlink(missing_ok=True)

    def delete_many(self, keys: list[str]) -> None:
        for key in keys:
            self.delete(key)

    def get_url(self, key: str, *, expires_in: int = 3600) -> str:
        return f"/api/media/{quote(key, safe='/')}"

    def _sign(self, fields: Mapping[str, str]) -> str:
        message = "\n".join(
            fields.get(name, "") for name in ("key", "Content-Type", "max_bytes", "expires")
        )
        return hmac.new(self.secret, message.encode("utf-8"), hashlib.sha256).hexdigest()

    def _path_for_key(self, key: str) -> Path:
        relative = PurePosixPath(key)
        if (
            "\\" in key
            or ":" in key
            or relative.is_absolute()
            or not relative.parts
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            raise ValueError("Invalid storage key")
        root = self.media_root.resolve()
        path = root.joinpath(*relative.parts).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Invalid storage key")
        return path
