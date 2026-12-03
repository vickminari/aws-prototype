from io import BytesIO
from uuid import uuid4

import pytest

from app.core.config import get_settings
from app.dependencies import get_storage
from app.models import MediaVariant
from app.services.storage import LocalStorageService, build_profile_image_key


@pytest.fixture
def local_media_storage(app, tmp_path):
    settings = app.dependency_overrides[get_settings]()
    storage = LocalStorageService(tmp_path, csrf_secret=settings.csrf_secret)
    app.dependency_overrides[get_storage] = lambda: storage
    return storage


def test_local_media_view_and_download_use_the_existing_session(
    logged_client, logged_user, media_factory, local_media_storage
):
    media = media_factory(logged_user, status="ready", original_filename="Canção ao vivo.jpg")
    local_media_storage.upload_fileobj(media.storage_key, BytesIO(b"0123456789"), "image/jpeg")

    detail = logged_client.get(f"/api/files/{media.id}")
    assert detail.status_code == 200
    urls = detail.json()
    inline = logged_client.get(urls["view_url"], headers={"Range": "bytes=2-5"})
    download = logged_client.get(urls["download_url"])

    assert inline.status_code == 206
    assert inline.content == b"2345"
    assert "content-disposition" not in inline.headers
    assert download.status_code == 200
    assert download.content == b"0123456789"
    assert (
        download.headers["content-disposition"]
        == "attachment; filename*=utf-8''Can%C3%A7%C3%A3o%20ao%20vivo.jpg"
    )
    assert download.headers["cache-control"] == "private, no-store"


def test_local_media_reads_require_the_owner(
    client, logged_client, logged_user, user_factory, media_factory, local_media_storage
):
    other_user = user_factory()
    file_id = uuid4()
    prefix = f"users/{other_user.id}/videos/{file_id}"
    media = media_factory(
        other_user,
        id=file_id,
        status="ready",
        media_type="video",
        storage_key=f"{prefix}/original.mp4",
        thumbnail_key=f"{prefix}/thumb.jpg",
        variants=[
            MediaVariant(
                label="720p",
                width=1280,
                height=720,
                size_bytes=100,
                storage_key=f"{prefix}/720p.mp4",
            )
        ],
    )
    pending = media_factory(logged_user, status="pending_upload")
    for key in (
        media.storage_key,
        media.thumbnail_key,
        media.variants[0].storage_key,
        pending.storage_key,
    ):
        local_media_storage.upload_fileobj(
            key, BytesIO(b"local object"), "application/octet-stream"
        )
        url = local_media_storage.get_url(key)
        assert client.get(url).status_code == 401
        assert logged_client.get(url).status_code == 404


def test_local_media_serves_the_current_profile_image(
    logged_client, logged_user, db_session, local_media_storage
):
    key = build_profile_image_key(logged_user.id, uuid4(), "png")
    logged_user.profile_image_key = key
    db_session.commit()
    local_media_storage.upload_fileobj(key, BytesIO(b"avatar"), "image/png")

    profile = logged_client.get("/api/users/me")
    assert profile.status_code == 200
    avatar = logged_client.get(profile.json()["profile_image_url"])
    assert avatar.status_code == 200
    assert avatar.content == b"avatar"
