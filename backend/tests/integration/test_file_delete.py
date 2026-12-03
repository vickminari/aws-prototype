from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app.core.config import get_settings
from app.dependencies import get_storage
from app.models import MediaObject, MediaVariant, Tag, VideoMetadata
from app.services.storage import LocalStorageService, StorageService
from tests.conftest import refresh_csrf


@pytest.fixture
def delete_storage(app, tmp_path):
    settings = app.dependency_overrides[get_settings]()
    local = LocalStorageService(media_root=tmp_path, csrf_secret=settings.csrf_secret)
    storage = Mock(spec=StorageService, wraps=local)
    app.dependency_overrides[get_storage] = lambda: storage
    return storage


def test_delete_file_removes_all_objects_and_refunds_only_original(
    csrf_client, auth_user, media_factory, db_session, delete_storage
):
    file_id = uuid4()
    prefix = f"users/{auth_user.id}/videos/{file_id}"
    original = f"{prefix}/original.mp4"
    thumbnail = f"{prefix}/thumb.jpg"
    derived = f"{prefix}/720p.mp4"
    media = media_factory(
        auth_user,
        id=file_id,
        status="ready",
        media_type="video",
        mime_type="video/mp4",
        extension="mp4",
        size_bytes=1200,
        storage_key=original,
        thumbnail_key=thumbnail,
        video=VideoMetadata(width=1920, height=1080),
        variants=[
            MediaVariant(
                label="1080p",
                width=1920,
                height=1080,
                size_bytes=1200,
                storage_key=original,
                is_original=True,
            ),
            MediaVariant(label="720p", width=1280, height=720, size_bytes=600, storage_key=derived),
        ],
        tags=[Tag(owner_id=auth_user.id, name="viagem")],
    )
    other = media_factory(auth_user, status="ready", size_bytes=2000, tags=media.tags[:])
    auth_user.storage_used_bytes = 3200
    db_session.commit()
    for key in (original, thumbnail, derived, other.storage_key):
        delete_storage.upload_fileobj(key, BytesIO(b"contents"), "application/octet-stream")

    response = csrf_client.delete(f"/api/files/{file_id}")

    assert response.status_code == 204
    assert response.content == b""
    delete_storage.delete_many.assert_called_once()
    (deleted_keys,) = delete_storage.delete_many.call_args.args
    assert sorted(deleted_keys) == sorted([original, thumbnail, derived])
    assert all(delete_storage.head(key) is None for key in deleted_keys)
    assert delete_storage.head(other.storage_key) is not None
    db_session.expire_all()
    assert db_session.get(MediaObject, file_id) is None
    assert db_session.get(VideoMetadata, file_id) is None
    assert db_session.scalar(select(MediaVariant).where(MediaVariant.media_id == file_id)) is None
    assert [tag.name for tag in other.tags] == ["viagem"]
    assert auth_user.storage_used_bytes == 2000


def test_delete_file_hides_another_users_file(
    csrf_client, auth_user, user_factory, media_factory, db_session, delete_storage
):
    owner = user_factory(storage_used_bytes=1200)
    media = media_factory(owner, status="ready", size_bytes=1200)

    response = csrf_client.delete(f"/api/files/{media.id}")
    missing = csrf_client.delete(f"/api/files/{uuid4()}")

    assert response.status_code == missing.status_code == 404
    assert response.json() == missing.json()
    assert response.json().get("code") == "NOT_FOUND"
    delete_storage.delete_many.assert_not_called()
    db_session.expire_all()
    assert db_session.get(MediaObject, media.id) is not None
    assert owner.storage_used_bytes == 1200


def test_delete_can_retry_after_partial_storage_failure(
    app, auth_user, media_factory, db_session, delete_storage
):
    file_id = uuid4()
    thumbnail = f"users/{auth_user.id}/images/{file_id}/thumb.webp"
    media = media_factory(
        auth_user, id=file_id, status="ready", size_bytes=1200, thumbnail_key=thumbnail
    )
    media_factory(auth_user, status="ready", size_bytes=2000)
    auth_user.storage_used_bytes = 3200
    db_session.commit()
    original = media.storage_key
    for key in (original, thumbnail):
        delete_storage.upload_fileobj(key, BytesIO(b"contents"), "application/octet-stream")

    def fail_after_deleting_thumbnail(_keys):
        delete_storage.delete(thumbnail)
        raise RuntimeError("storage deletion interrupted")

    delete_storage.delete_many.side_effect = fail_after_deleting_thumbnail
    client = TestClient(app, raise_server_exceptions=False)
    refresh_csrf(client)

    failed = client.delete(f"/api/files/{file_id}")

    assert 500 <= failed.status_code < 600
    assert delete_storage.head(original) is not None
    assert delete_storage.head(thumbnail) is None
    db_session.expire_all()
    assert db_session.get(MediaObject, file_id) is not None
    assert auth_user.storage_used_bytes == 3200

    delete_storage.delete_many.side_effect = None
    retried = client.delete(f"/api/files/{file_id}")
    repeated = client.delete(f"/api/files/{file_id}")

    assert retried.status_code == 204
    assert repeated.status_code == 404
    assert delete_storage.delete_many.call_count == 2
    assert delete_storage.head(original) is None
    db_session.expire_all()
    assert db_session.get(MediaObject, file_id) is None
    assert auth_user.storage_used_bytes == 2000


def test_storage_usage_tracks_upload_and_deletion(csrf_client, auth_user, app, delete_storage):
    get_test_settings = app.dependency_overrides[get_settings]
    settings = get_test_settings().model_copy(update={"user_quota_bytes": 8192})
    app.dependency_overrides[get_settings] = lambda: settings
    data = BytesIO()
    Image.new("RGB", (4, 3), color="red").save(data, format="PNG")
    contents = data.getvalue()
    storage_url = "/api/users/me/storage"

    before = csrf_client.get(storage_url)
    assert before.status_code == 200
    assert before.json() == {"used_bytes": 0, "quota_bytes": 8192}

    initialized = csrf_client.post(
        "/api/files/uploads",
        json={
            "filename": "image.png",
            "size_bytes": len(contents) + 100,
            "content_type": "image/png",
        },
    )
    assert initialized.status_code == 201
    ticket = initialized.json()
    file_url = f"/api/files/{ticket['file_id']}"
    reserved = csrf_client.get(storage_url)
    assert reserved.status_code == 200
    assert reserved.json() == {"used_bytes": len(contents) + 100, "quota_bytes": 8192}

    uploaded = csrf_client.post(
        ticket["upload"]["url"],
        data=ticket["upload"]["fields"],
        files={"file": ("image.png", contents, "image/png")},
    )
    assert uploaded.status_code == 204
    assert csrf_client.post(f"{file_url}/complete").status_code == 200
    completed = csrf_client.get(storage_url)
    assert completed.status_code == 200
    assert completed.json() == {"used_bytes": len(contents), "quota_bytes": 8192}

    assert csrf_client.delete(file_url).status_code == 204
    after = csrf_client.get(storage_url)
    assert after.status_code == 200
    assert after.json() == {"used_bytes": 0, "quota_bytes": 8192}


def test_local_upload_requires_a_pending_reservation(csrf_client, auth_user, delete_storage):
    initialized = csrf_client.post(
        "/api/files/uploads",
        json={"filename": "image.png", "size_bytes": 16, "content_type": "image/png"},
    )
    assert initialized.status_code == 201
    ticket = initialized.json()
    assert csrf_client.delete(f"/api/files/{ticket['file_id']}").status_code == 204

    upload = ticket["upload"]
    response = csrf_client.post(
        upload["url"],
        data=upload["fields"],
        files={"file": ("image.png", b"contents", "image/png")},
    )

    assert response.status_code == 404
    delete_storage.upload_fileobj.assert_not_called()
