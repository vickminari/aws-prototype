import base64
import json
from io import BytesIO
from urllib.parse import parse_qs, urlparse

import boto3
import httpx2
import pytest
from moto import mock_aws
from moto.server import ThreadedMotoServer

from app.core.config import Settings
from app.services.storage import build_media_key, build_profile_image_key, create_storage
from app.services.storage.local import LocalStorageService
from app.services.storage.s3 import S3StorageService


@pytest.fixture
def moto_s3_endpoint():
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    try:
        host, port = server.get_host_and_port()
        yield f"http://{host}:{port}"
    finally:
        server.stop()


@pytest.fixture
def s3_storage():
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-2")
        client.create_bucket(
            Bucket="media",
            CreateBucketConfiguration={"LocationConstraint": "us-east-2"},
        )
        yield S3StorageService("media", "us-east-2")


def test_s3_presigned_post_has_exact_key_type_and_size_conditions(s3_storage):
    ticket = s3_storage.create_upload(
        "users/1/images/file/original.png", "image/png", 100, expires_in=60
    )

    policy_field = next(value for key, value in ticket.fields.items() if key.lower() == "policy")
    policy = json.loads(base64.b64decode(policy_field))
    assert ticket.url.startswith("https://media.s3.")
    assert ticket.fields["key"] == "users/1/images/file/original.png"
    assert ticket.fields["Content-Type"] == "image/png"
    assert {"key": "users/1/images/file/original.png"} in policy["conditions"]
    assert {"Content-Type": "image/png"} in policy["conditions"]
    # Moto accepts oversized POSTs; AWS enforces the signed size condition.
    assert ["content-length-range", 1, 100] in policy["conditions"]


def test_s3_presigned_post_accepts_within_limit(moto_s3_endpoint, monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    client = boto3.client(
        "s3",
        region_name="us-east-2",
        endpoint_url=moto_s3_endpoint,
    )
    client.create_bucket(
        Bucket="media",
        CreateBucketConfiguration={"LocationConstraint": "us-east-2"},
    )
    storage = S3StorageService("media", "us-east-2", endpoint_url=moto_s3_endpoint)

    accepted_key = "users/1/images/accepted/original.png"
    accepted_ticket = storage.create_upload(accepted_key, "image/png", 4, expires_in=60)
    accepted = httpx2.post(
        accepted_ticket.url,
        data=accepted_ticket.fields,
        files={"file": ("original.png", b"1234", "image/png")},
    )
    assert accepted.status_code in {200, 201, 204}
    assert storage.head(accepted_key) is not None


def test_s3_read_write_head_download_and_delete(s3_storage, tmp_path):
    source = BytesIO(b"0123456789")
    s3_storage.upload_fileobj("users/1/profile/photo.png", source, "image/png")

    info = s3_storage.head("users/1/profile/photo.png")
    assert info is not None
    assert (info.size_bytes, info.content_type) == (10, "image/png")
    assert s3_storage.head("missing") is None
    assert s3_storage.read_range("users/1/profile/photo.png", 2, 5) == b"2345"

    downloaded = tmp_path / "download.png"
    s3_storage.download_to("users/1/profile/photo.png", downloaded)
    assert downloaded.read_bytes() == b"0123456789"

    upload_path = tmp_path / "upload.png"
    upload_path.write_bytes(b"second")
    s3_storage.upload_file("users/1/images/file/original.png", upload_path, "image/png")
    s3_storage.delete_many(
        ["users/1/profile/photo.png", "users/1/images/file/original.png", "missing"]
    )
    assert s3_storage.head("users/1/profile/photo.png") is None
    assert s3_storage.head("users/1/images/file/original.png") is None


def test_s3_download_url_sets_inline_or_attachment_disposition(s3_storage):
    inline_url = s3_storage.get_url("users/1/images/id/original.png")
    download_url = s3_storage.get_url(
        "users/1/images/id/original.png", download_name="imagem final.png"
    )

    assert "response-content-disposition=inline" in inline_url
    assert "attachment" in download_url
    disposition = parse_qs(urlparse(download_url).query)["response-content-disposition"][0]
    assert "imagem%20final.png" in disposition


def test_local_storage_supports_file_operations(tmp_path):
    storage = LocalStorageService(tmp_path, csrf_secret="secret")
    key = "users/1/profile/photo.png"
    storage.upload_fileobj(key, BytesIO(b"0123456789"), "image/png")

    info = storage.head(key)
    assert info is not None
    assert info.size_bytes == 10
    assert storage.read_range(key, 2, 5) == b"2345"

    downloaded = tmp_path / "download.png"
    storage.download_to(key, downloaded)
    assert downloaded.read_bytes() == b"0123456789"

    upload_path = tmp_path / "upload.png"
    upload_path.write_bytes(b"second")
    storage.upload_file("users/1/images/id/original.png", upload_path, "image/png")
    assert storage.head("users/1/images/id/original.png").size_bytes == 6
    assert storage.get_url(key) == "/api/media/users/1/profile/photo.png"

    storage.delete_many([key, "users/1/images/id/original.png", "missing"])
    assert storage.head(key) is None


def test_local_storage_rejects_keys_outside_media_root(tmp_path):
    storage = LocalStorageService(tmp_path / "media", csrf_secret="secret")

    with pytest.raises(ValueError):
        storage.upload_fileobj("../outside", BytesIO(b"data"), "text/plain")


def test_storage_key_helpers_build_profile_and_media_paths():
    assert build_media_key("user-id", "videos", "file-id", "720p.mp4") == (
        "users/user-id/videos/file-id/720p.mp4"
    )
    assert build_profile_image_key("user-id", "image-id", "webp") == (
        "users/user-id/profile/image-id.webp"
    )

    with pytest.raises(ValueError):
        build_media_key("user-id", "images", "file-id", "../outside.png")
    with pytest.raises(ValueError):
        build_profile_image_key("user-id", "image-id", "svg")


def test_create_storage_passes_configured_s3_endpoint():
    settings = Settings(
        _env_file=None,
        environment="test",
        storage_backend="s3",
        s3_bucket="media",
        aws_endpoint_url="http://localhost:9000",
    )

    storage = create_storage(settings)

    assert isinstance(storage, S3StorageService)
    assert storage.client.meta.endpoint_url == "http://localhost:9000"
