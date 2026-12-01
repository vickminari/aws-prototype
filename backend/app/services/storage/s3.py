from pathlib import Path
from typing import BinaryIO

from botocore.exceptions import ClientError
from fastapi import UploadFile

from app.services.storage.base import StorageService, read_image


class S3StorageService(StorageService):
    """S3 storage using the instance role in production."""

    def __init__(self, bucket: str, region: str) -> None:
        import boto3

        self.bucket = bucket
        self.client = boto3.client("s3", region_name=region)

    def create_upload(
        self, key: str, content_type: str, max_bytes: int, expires_in: int
    ) -> dict[str, object]:
        return self.client.generate_presigned_post(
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

    def head(self, key: str) -> dict[str, int | str] | None:
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise
        return {
            "size_bytes": response["ContentLength"],
            "content_type": response.get("ContentType", ""),
        }

    def read_range(self, key: str, start: int, end: int) -> bytes:
        if start < 0 or end < start:
            raise ValueError("Invalid byte range")
        response = self.client.get_object(Bucket=self.bucket, Key=key, Range=f"bytes={start}-{end}")
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def download_to(self, key: str, path: str | Path) -> None:
        self.client.download_file(self.bucket, key, str(path))

    def upload_file(self, key: str, path: str | Path, content_type: str) -> None:
        self.client.upload_file(
            str(path),
            self.bucket,
            key,
            ExtraArgs={"ContentType": content_type},
        )

    def upload_fileobj(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=fileobj,
            ContentType=content_type,
        )

    def upload(self, key: str, file: UploadFile) -> None:
        content, extension = read_image(file)
        content_types = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
        from io import BytesIO

        self.upload_fileobj(key, BytesIO(content), content_types[extension])

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def delete_many(self, keys: list[str]) -> None:
        for start in range(0, len(keys), 1000):
            response = self.client.delete_objects(
                Bucket=self.bucket,
                Delete={"Objects": [{"Key": key} for key in keys[start : start + 1000]]},
            )
            errors = response.get("Errors", [])
            if errors:
                raise RuntimeError(f"S3 failed to delete objects: {errors}")

    def get_url(self, key: str, *, expires_in: int = 3600) -> str:
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=expires_in,
        )
