import base64
import json
from io import BytesIO

import boto3
import pytest
from moto import mock_aws

from app.services.storage.keys import staging_upload_key
from app.services.storage.s3 import S3StorageService

BUCKET = "media-upload-tests"
REGION = "us-east-2"


@pytest.fixture
def storage():
    with mock_aws():
        client = boto3.client(
            "s3",
            region_name=REGION,
            aws_access_key_id="testing",
            aws_secret_access_key="testing",
        )
        client.create_bucket(
            Bucket=BUCKET,
            CreateBucketConfiguration={"LocationConstraint": REGION},
        )
        yield S3StorageService(BUCKET, REGION)


def test_s3_signed_upload_has_exact_key_type_and_size_conditions(storage):
    ticket = storage.create_upload("users/u/images/f/original.png", "image/png", 4096, 900)
    policy = json.loads(base64.b64decode(ticket.fields["policy"]))

    assert ticket.url
    assert ticket.fields["key"] == "users/u/images/f/original.png"
    assert ticket.fields["Content-Type"] == "image/png"
    assert {"key": "users/u/images/f/original.png"} in policy["conditions"]
    assert {"Content-Type": "image/png"} in policy["conditions"]
    assert ["content-length-range", 1, 4096] in policy["conditions"]


def test_s3_head_range_download_and_delete_many(storage, tmp_path):
    key = "users/u/images/f/original.png"
    content = b"\x89PNG\r\n\x1a\n" + b"image bytes"
    storage.upload_fileobj(key, BytesIO(content), "image/png")

    info = storage.head(key)
    assert info is not None
    assert (info.size_bytes, info.content_type) == (len(content), "image/png")
    assert storage.read_range(key, 0, 7) == b"\x89PNG\r\n\x1a\n"
    assert storage.head("users/u/missing") is None

    downloaded = tmp_path / "download.png"
    storage.download_to(key, downloaded)
    assert downloaded.read_bytes() == content

    storage.delete_many([key])
    assert storage.head(key) is None


def test_s3_copy_keeps_the_original_independent_of_staging_cleanup(storage):
    original = "users/u/images/f/original.png"
    staging = staging_upload_key(original)
    content = b"image bytes"
    storage.upload_fileobj(staging, BytesIO(content), "image/png")

    storage.copy(staging, original)
    storage.delete(staging)

    assert storage.head(staging) is None
    assert storage.read_range(original, 0, len(content) - 1) == content
