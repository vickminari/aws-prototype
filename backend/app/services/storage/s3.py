from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

from botocore.exceptions import ClientError
from fastapi import UploadFile

from app.services.storage.base import ObjectInfo, StorageService, UploadForm, read_image


class S3StorageService(StorageService):
    """S3 storage using the instance role in production."""

    def __init__(self, bucket: str, region: str, endpoint_url: str | None = None) -> None:
        import boto3

        self.bucket = bucket
        self.client = boto3.client("s3", region_name=region, endpoint_url=endpoint_url)

    def create_upload(
        self, key: str, content_type: str, max_bytes: int, expires_in: int
    ) -> UploadForm:
        if max_bytes < 1 or expires_in < 1:
            raise ValueError("upload size and expiration must be positive")
        result = self.client.generate_presigned_post(
            Bucket=self.bucket,
            Key=key,
            Fields={"Content-Type": content_type},
            Conditions=[
                {"key": key},
                {"Content-Type": content_type},
                ["content-length-range", 1, max_bytes],
            ],
            ExpiresIn=expires_in,
        )
        return UploadForm(url=result["url"], fields=result["fields"])

    def head(self, key: str) -> ObjectInfo | None:
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            error = exc.response.get("Error", {})
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status == 404 or error.get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise
        return ObjectInfo(
            size_bytes=response["ContentLength"],
            content_type=response.get("ContentType", "application/octet-stream"),
        )

    def copy(self, source_key: str, destination_key: str) -> None:
        self.client.copy_object(
            Bucket=self.bucket,
            Key=destination_key,
            CopySource={"Bucket": self.bucket, "Key": source_key},
        )

    def read_range(self, key: str, start: int, end: int) -> bytes:
        self._validate_range(start, end)
        response = self.client.get_object(Bucket=self.bucket, Key=key, Range=f"bytes={start}-{end}")
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def download_to(self, key: str, path: Path) -> None:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(self.bucket, key, str(destination))

    def upload_file(self, key: str, path: Path, content_type: str) -> None:
        self.client.upload_file(
            str(path), self.bucket, key, ExtraArgs={"ContentType": content_type}
        )

    def upload_fileobj(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        self.client.upload_fileobj(
            fileobj, self.bucket, key, ExtraArgs={"ContentType": content_type}
        )

    def upload(self, key: str, file: UploadFile) -> None:
        content, extension = read_image(file.file)
        content_types = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
        from io import BytesIO

        self.upload_fileobj(key, BytesIO(content), content_types[extension])

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def delete_many(self, keys: Sequence[str]) -> None:
        for offset in range(0, len(keys), 1000):
            batch = keys[offset : offset + 1000]
            if not batch:
                continue
            response = self.client.delete_objects(
                Bucket=self.bucket,
                Delete={"Objects": [{"Key": key} for key in batch], "Quiet": True},
            )
            if response.get("Errors"):
                raise RuntimeError("S3 failed to delete one or more objects")

    def get_url(self, key: str, *, download_name: str | None = None, expires_in: int = 3600) -> str:
        disposition = "inline"
        if download_name is not None:
            disposition = f"attachment; filename*=UTF-8''{quote(download_name, safe='')}"
        return self.client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ResponseContentDisposition": disposition,
            },
            ExpiresIn=expires_in,
        )

    @staticmethod
    def _validate_range(start: int, end: int) -> None:
        if start < 0 or end < start:
            raise ValueError("invalid byte range")
