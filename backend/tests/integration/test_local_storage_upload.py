from fastapi.testclient import TestClient

from app.core.config import Settings
from app.dependencies import get_db, get_storage
from app.main import create_app
from app.services.storage.local import LocalStorageService


def _client(storage, settings, db_session=None):
    app = create_app(settings)
    app.dependency_overrides[get_storage] = lambda: storage
    if db_session is not None:
        app.dependency_overrides[get_db] = lambda: db_session
    return TestClient(app)


def test_local_signed_upload_is_accepted_without_csrf(tmp_path, media_factory, db_session):
    settings = Settings(
        _env_file=None,
        environment="test",
        csrf_secret="storage-test-secret-that-is-long-enough",
    )
    storage = LocalStorageService(tmp_path, csrf_secret=settings.csrf_secret)
    client = _client(storage, settings, db_session)
    key = media_factory().storage_key
    ticket = storage.create_upload(key, "image/png", 16, expires_in=60)

    response = client.post(
        ticket.url,
        data=ticket.fields,
        files={"file": ("original.png", b"small image", "image/png")},
    )

    assert response.status_code == 204
    assert storage.head(key).size_bytes == len(b"small image")


def test_local_signed_upload_rejects_tampered_expired_and_oversized_requests(tmp_path):
    settings = Settings(
        _env_file=None,
        environment="test",
        csrf_secret="storage-test-secret-that-is-long-enough",
    )
    storage = LocalStorageService(tmp_path, csrf_secret=settings.csrf_secret)
    client = _client(storage, settings)
    key = "users/1/images/file/original.png"
    ticket = storage.create_upload(key, "image/png", 4, expires_in=60)

    tampered = ticket.fields | {"key": "users/2/images/file/original.png"}
    response = client.post(
        ticket.url,
        data=tampered,
        files={"file": ("original.png", b"1234", "image/png")},
    )
    assert response.status_code == 403

    expired = ticket.fields | {"expires": "1"}
    response = client.post(
        ticket.url,
        data=expired,
        files={"file": ("original.png", b"1234", "image/png")},
    )
    assert response.status_code == 403

    response = client.post(
        ticket.url,
        data=ticket.fields,
        files={"file": ("original.png", b"12345", "image/png")},
    )
    assert response.status_code == 413
    assert storage.head(key) is None
