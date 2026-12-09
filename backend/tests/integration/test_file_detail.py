from unittest.mock import Mock
from urllib.parse import urlencode
from uuid import uuid4

import pytest

from app.dependencies import get_storage
from app.models import AudioMetadata, MediaVariant, Tag, VideoMetadata
from app.services.storage import StorageService


@pytest.fixture
def detail_storage(app):
    storage = Mock(spec=StorageService)

    def get_url(key, *, download_name=None, expires_in=3600):
        params = {"signature": "test", "expires_in": expires_in}
        if download_name is not None:
            params["download"] = download_name
        return f"https://storage.example/{key}?{urlencode(params)}"

    storage.get_url.side_effect = get_url
    app.dependency_overrides[get_storage] = lambda: storage
    return storage


def test_get_file_returns_metadata_and_signed_urls(
    client, auth_user, media_factory, detail_storage
):
    file_id = uuid4()
    prefix = f"users/{auth_user.id}/videos/{file_id}"
    media = media_factory(
        auth_user,
        id=file_id,
        media_type="video",
        name="Viagem editada.mp4",
        original_filename="Viagem de João.mp4",
        description="Vídeo de férias",
        genre="viagem",
        extension="mp4",
        mime_type="video/mp4",
        storage_key=f"{prefix}/original.mp4",
        thumbnail_key=f"{prefix}/thumb.jpg",
        status="ready",
        video=VideoMetadata(duration_seconds=12.5, width=1080, height=1920),
        tags=[Tag(owner_id=auth_user.id, name="férias")],
        variants=[
            MediaVariant(
                label="720p",
                width=720,
                height=1280,
                size_bytes=600,
                storage_key=f"{prefix}/720p.mp4",
            ),
            MediaVariant(
                label="1080p",
                width=1080,
                height=1920,
                size_bytes=2048,
                storage_key=f"{prefix}/original.mp4",
                is_original=True,
            ),
        ],
    )

    response = client.get(f"/api/files/{media.id}")

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == str(media.id)
    assert data["name"] == "Viagem editada.mp4"
    assert data["original_filename"] == "Viagem de João.mp4"
    assert data["description"] == "Vídeo de férias"
    assert data["genre"] == "viagem"
    assert data["tags"] == ["férias"]
    assert data["duration_seconds"] == 12.5
    assert data["video"]["height"] == 1920
    assert data["video"]["width"] == 1080
    assert data["image"] is None
    assert data["audio"] is None
    assert data["thumbnail_url"].startswith(f"https://storage.example/{prefix}/thumb.jpg?")
    assert data["view_url"].startswith(f"https://storage.example/{prefix}/original.mp4?")
    assert "download=" not in data["view_url"]
    assert "download=Viagem+de+Jo%C3%A3o.mp4" in data["download_url"]

    variants = {variant["label"]: variant for variant in data["variants"]}
    assert set(variants) == {"720p", "1080p"}
    assert variants["720p"]["url"].startswith(f"https://storage.example/{prefix}/720p.mp4?")
    assert variants["720p"]["size_bytes"] == 600
    assert variants["720p"]["is_original"] is False
    assert variants["1080p"]["url"] == data["view_url"]
    assert variants["1080p"]["is_original"] is True
    assert data["default_variant"] == "1080p"


def test_get_audio_file_without_thumbnail_or_variants(
    client, auth_user, media_factory, detail_storage
):
    media = media_factory(
        auth_user,
        media_type="audio",
        mime_type="audio/mpeg",
        extension="mp3",
        name="Canção.mp3",
        original_filename="Canção.mp3",
        status="ready",
        audio=AudioMetadata(duration_seconds=30, codec="mp3"),
    )

    response = client.get(f"/api/files/{media.id}")

    assert response.status_code == 200
    data = response.json()
    assert data["duration_seconds"] == 30
    assert data["audio"]["codec"] == "mp3"
    assert data["image"] is None
    assert data["video"] is None
    assert data["thumbnail_url"] is None
    assert data["variants"] == []
    assert data["default_variant"] is None


def test_get_pending_upload_does_not_sign_read_urls(
    client, auth_user, media_factory, detail_storage
):
    media = media_factory(auth_user, status="pending_upload")

    response = client.get(f"/api/files/{media.id}")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "pending_upload"
    assert data["view_url"] is None
    assert data["download_url"] is None
    detail_storage.get_url.assert_not_called()


def test_get_file_hides_another_users_file(client, auth_user, media_factory, detail_storage):
    other_file = media_factory(status="ready")

    other_response = client.get(f"/api/files/{other_file.id}")
    missing_response = client.get(f"/api/files/{uuid4()}")

    assert other_response.status_code == missing_response.status_code == 404
    assert other_response.json() == missing_response.json()
    assert other_response.json().get("code") == "NOT_FOUND"
    detail_storage.get_url.assert_not_called()
