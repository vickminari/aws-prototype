from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import UUID

import pytest
from PIL import Image

from app.dependencies import get_current_user, get_storage
from app.models import MediaObject
from app.services.storage.base import ObjectInfo, UploadForm
from app.services.storage.local import LocalStorageService

MB = 1024 * 1024
MAX_UPLOAD_BYTES = 100 * MB


class FakeUploadStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.deleted: list[str] = []

    def create_upload(self, key: str, content_type: str, max_bytes: int, expires_in: int):
        return UploadForm(
            url="https://storage.example/upload",
            fields={"key": key, "Content-Type": content_type},
        )

    def head(self, key: str):
        content = self.objects.get(key)
        return None if content is None else ObjectInfo(len(content), "application/octet-stream")

    def read_range(self, key: str, start: int, end: int) -> bytes:
        return self.objects[key][start : end + 1]

    def write(self, key: str, content: bytes) -> None:
        self.objects[key] = content

    def copy(self, source_key: str, destination_key: str) -> None:
        self.objects[destination_key] = self.objects[source_key]

    def download_to(self, key: str, path: str | Path) -> None:
        Path(path).write_bytes(self.objects[key])

    def upload_file(self, key: str, path: str | Path, content_type: str) -> None:
        self.objects[key] = Path(path).read_bytes()

    def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.objects.pop(key, None)

    def delete_many(self, keys: list[str]) -> None:
        for key in keys:
            self.delete(key)

    def get_url(self, key: str, *, download_name: str | None = None, expires_in: int = 3600) -> str:
        return f"https://storage.example/{key}"


@pytest.fixture
def upload_storage(app):
    storage = FakeUploadStorage()
    app.dependency_overrides[get_storage] = lambda: storage
    return storage


def _init_payload(
    filename: str = "photo.png", size_bytes: int = 1024, content_type: str = "image/png"
):
    return {"filename": filename, "size_bytes": size_bytes, "content_type": content_type}


def _init_upload(client, **payload):
    return client.post("/api/files/uploads", json=_init_payload(**payload))


def _successful_init_upload(client, **payload):
    response = _init_upload(client, **payload)
    assert response.status_code == 201
    data = response.json()
    assert data["file_id"]
    assert data["upload"]["url"]
    assert data["upload"]["fields"]["key"]
    assert data["expires_in"] > 0
    return data


def _complete_upload(client, file_id: str):
    return client.post(f"/api/files/{file_id}/complete")


def _media_for(db_session, file_id: str) -> MediaObject:
    media = db_session.get(MediaObject, UUID(file_id))
    assert media is not None
    return media


def _png_bytes() -> bytes:
    image = Image.new("RGB", (4, 3), color="red")
    content = BytesIO()
    image.save(content, format="PNG")
    return content.getvalue()


def test_init_upload_reserves_quota_at_exact_boundary(
    csrf_client, auth_user, upload_storage, db_session
):
    auth_user.storage_used_bytes = 99 * MB
    db_session.commit()

    too_large = _init_upload(
        csrf_client, filename="large.png", size_bytes=2 * MB, content_type="image/png"
    )
    accepted = _init_upload(
        csrf_client, filename="Canção.png", size_bytes=1 * MB, content_type="image/png"
    )

    assert too_large.status_code == 413
    assert too_large.json()["code"] == "QUOTA_EXCEEDED"
    assert accepted.status_code == 201
    assert accepted.json()["upload"]["fields"]["key"]
    assert accepted.json()["expires_in"] > 0
    assert auth_user.storage_used_bytes == 100 * MB
    assert _media_for(db_session, accepted.json()["file_id"]).search_text == "cancao.png"


def test_init_upload_removes_abandoned_upload_and_releases_quota(
    csrf_client, auth_user, upload_storage, media_factory, db_session
):
    abandoned = media_factory(
        auth_user,
        size_bytes=2 * MB,
        created_at=datetime.now(UTC) - timedelta(hours=2),
    )
    auth_user.storage_used_bytes = 2 * MB
    upload_storage.write(abandoned.storage_key, b"abandoned")
    db_session.commit()

    response = _init_upload(
        csrf_client, filename="new.png", size_bytes=1 * MB, content_type="image/png"
    )

    assert response.status_code == 201
    db_session.expire_all()
    assert db_session.get(MediaObject, abandoned.id) is None
    assert abandoned.storage_key in upload_storage.deleted
    assert auth_user.storage_used_bytes == 1 * MB


def test_init_upload_rejects_file_over_maximum(csrf_client, auth_user):
    response = _init_upload(
        csrf_client,
        filename="too-large.png",
        size_bytes=MAX_UPLOAD_BYTES + 1,
        content_type="image/png",
    )

    assert response.status_code == 422
    assert response.json()["code"] == "FILE_TOO_LARGE"
    assert auth_user.storage_used_bytes == 0


def test_init_upload_rejects_unsupported_extension(csrf_client, auth_user):
    response = _init_upload(
        csrf_client, filename="document.exe", size_bytes=1024, content_type="image/png"
    )

    assert response.status_code == 422
    assert response.json()["code"] == "UNSUPPORTED_FILE"
    assert auth_user.storage_used_bytes == 0


def test_complete_rejects_content_mismatch_and_releases_quota(
    csrf_client, auth_user, upload_storage, db_session
):
    initialized = _successful_init_upload(csrf_client)
    media = _media_for(db_session, initialized["file_id"])
    upload_storage.write(media.storage_key, b"plain text, not a PNG")

    response = _complete_upload(csrf_client, str(media.id))

    assert response.status_code == 422
    assert response.json()["code"] == "UNSUPPORTED_FILE"
    assert media.storage_key in upload_storage.deleted
    assert auth_user.storage_used_bytes == 0


def test_complete_without_stored_object_returns_upload_missing(
    csrf_client, auth_user, db_session, upload_storage
):
    initialized = _successful_init_upload(csrf_client)

    response = _complete_upload(csrf_client, initialized["file_id"])

    assert response.status_code == 409
    assert response.json()["code"] == "UPLOAD_MISSING"


def test_complete_rejects_object_larger_than_declared_size(
    csrf_client, auth_user, db_session, upload_storage
):
    content = _png_bytes()
    initialized = _successful_init_upload(
        csrf_client,
        filename="image.png",
        size_bytes=len(content) - 1,
        content_type="image/png",
    )
    media = _media_for(db_session, initialized["file_id"])
    staging_key = initialized["upload"]["fields"]["key"]
    assert staging_key.startswith("users/_pending/")
    assert staging_key != media.storage_key
    upload_storage.write(staging_key, content)

    response = _complete_upload(csrf_client, str(media.id))

    assert response.status_code == 409
    assert response.json()["code"] == "UPLOAD_MISSING"


def test_complete_only_succeeds_once(csrf_client, auth_user, db_session, upload_storage):
    initialized = _successful_init_upload(csrf_client)
    media = _media_for(db_session, initialized["file_id"])
    upload_storage.write(media.storage_key, _png_bytes())

    first = _complete_upload(csrf_client, str(media.id))
    second = _complete_upload(csrf_client, str(media.id))

    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json()["code"] == "UPLOAD_NOT_PENDING"


def test_complete_hides_another_users_upload(
    csrf_client, auth_user, app, user_factory, db_session, upload_storage
):
    initialized = _successful_init_upload(csrf_client)
    another_user = user_factory()
    app.dependency_overrides[get_current_user] = lambda: another_user

    response = _complete_upload(csrf_client, initialized["file_id"])

    assert response.status_code == 404


def test_complete_image_returns_ready_file_with_thumbnail_and_properties(
    csrf_client, auth_user, db_session, upload_storage
):
    content = _png_bytes()
    initialized = _successful_init_upload(
        csrf_client,
        filename="image.png",
        size_bytes=len(content) + 10,
        content_type="image/png",
    )
    media = _media_for(db_session, initialized["file_id"])
    staging_key = initialized["upload"]["fields"]["key"]
    assert staging_key != media.storage_key
    upload_storage.write(staging_key, content)

    response = _complete_upload(csrf_client, str(media.id))

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ready"
    assert data["thumbnail_url"]
    assert data["image"]["width"] == 4
    assert data["image"]["height"] == 3
    assert media.thumbnail_key in upload_storage.objects
    assert upload_storage.objects[media.storage_key] == content
    assert staging_key not in upload_storage.objects
    assert auth_user.storage_used_bytes == len(content)


def test_complete_svg_with_root_after_signature_prefix(
    csrf_client, auth_user, db_session, upload_storage
):
    content = (
        b"<!--"
        + b"x" * 80
        + b'--><svg xmlns="http://www.w3.org/2000/svg" width="640" height="480"/>'
    )
    initialized = _successful_init_upload(
        csrf_client,
        filename="image.svg",
        size_bytes=len(content),
        content_type="image/svg+xml",
    )
    media = _media_for(db_session, initialized["file_id"])
    staging_key = initialized["upload"]["fields"]["key"]
    upload_storage.write(staging_key, content)

    response = _complete_upload(csrf_client, str(media.id))

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ready"
    assert data["image"]["width"] == 640
    assert data["image"]["height"] == 480
    assert upload_storage.objects[media.thumbnail_key] == content
    assert auth_user.storage_used_bytes == len(content)


def test_complete_rejects_non_svg_xml_after_signature_prefix(
    csrf_client, auth_user, db_session, upload_storage
):
    content = b"<!--" + b"x" * 80 + b"--><html/>"
    initialized = _successful_init_upload(
        csrf_client,
        filename="image.svg",
        size_bytes=len(content),
        content_type="image/svg+xml",
    )
    media = _media_for(db_session, initialized["file_id"])
    staging_key = initialized["upload"]["fields"]["key"]
    upload_storage.write(staging_key, content)

    response = _complete_upload(csrf_client, str(media.id))

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_MEDIA"
    assert media.storage_key in upload_storage.deleted
    assert auth_user.storage_used_bytes == 0


def test_complete_video_queues_file_for_processing(
    csrf_client, auth_user, app, db_session, upload_storage
):
    content = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
    initialized = _successful_init_upload(
        csrf_client,
        filename="clip.mp4",
        size_bytes=len(content),
        content_type="video/mp4",
    )
    from app.dependencies import get_queue

    queue = app.dependency_overrides[get_queue]()
    media = _media_for(db_session, initialized["file_id"])
    upload_storage.write(media.storage_key, content)

    response = _complete_upload(csrf_client, str(media.id))

    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    messages = queue.receive(max_messages=10, wait_seconds=0)
    assert len(messages) == 1
    assert messages[0].body["file_id"] == str(media.id)
    assert messages[0].body["media_type"] == "video"
    assert messages[0].body["requested_at"]


def test_local_storage_upload_accepts_valid_ticket_without_csrf(
    client, app, tmp_path, media_factory
):
    from app.core.config import get_settings

    settings = app.dependency_overrides[get_settings]()
    storage = LocalStorageService(media_root=tmp_path, csrf_secret=settings.csrf_secret)
    app.dependency_overrides[get_storage] = lambda: storage
    content = _png_bytes()
    media = media_factory()
    ticket = storage.create_upload(media.storage_key, "image/png", len(content), expires_in=900)

    response = client.post(
        ticket.url,
        data=ticket.fields,
        files={"file": ("photo.png", content, "image/png")},
    )

    assert response.status_code == 204
    assert storage.read_range(media.storage_key, 0, len(content) - 1) == content


def test_local_storage_upload_rejects_modified_ticket(client, app, tmp_path):
    from app.core.config import get_settings

    settings = app.dependency_overrides[get_settings]()
    storage = LocalStorageService(media_root=tmp_path, csrf_secret=settings.csrf_secret)
    app.dependency_overrides[get_storage] = lambda: storage
    ticket = storage.create_upload(
        "users/u/images/f/original.png", "image/png", 100, expires_in=900
    )
    fields = ticket.fields | {"key": "users/other/images/f/original.png"}

    response = client.post(
        ticket.url,
        data=fields,
        files={"file": ("photo.png", _png_bytes(), "image/png")},
    )

    assert response.status_code == 403
    assert storage.head("users/other/images/f/original.png") is None
