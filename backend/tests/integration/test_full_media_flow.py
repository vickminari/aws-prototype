from io import BytesIO

from PIL import Image

from app.core.config import get_settings
from app.dependencies import get_storage
from app.services.storage import LocalStorageService
from tests.conftest import refresh_csrf


def _png_bytes() -> bytes:
    image = Image.new("RGB", (4, 3), color="red")
    content = BytesIO()
    image.save(content, format="PNG")
    return content.getvalue()


def test_registered_user_completes_local_media_lifecycle(app, csrf_client, tmp_path):
    registration = {
        "full_name": "Maria Silva",
        "username": "maria.integracao",
        "email": "maria.integracao@example.com",
        "password": "Senha-de-teste-123",
    }

    registered = csrf_client.post("/api/auth/register", json=registration)
    assert registered.status_code == 201

    login = csrf_client.post(
        "/api/auth/login",
        data={"username": registration["username"], "password": registration["password"]},
    )
    assert login.status_code == 200
    refresh_csrf(csrf_client)

    settings = app.dependency_overrides[get_settings]()
    storage = LocalStorageService(tmp_path, csrf_secret=settings.csrf_secret)
    app.dependency_overrides[get_storage] = lambda: storage
    content = _png_bytes()

    initialized = csrf_client.post(
        "/api/files/uploads",
        json={
            "filename": "capa.png",
            "size_bytes": len(content),
            "content_type": "image/png",
        },
    )
    assert initialized.status_code == 201
    ticket = initialized.json()
    file_url = f"/api/files/{ticket['file_id']}"

    uploaded = csrf_client.post(
        ticket["upload"]["url"],
        data=ticket["upload"]["fields"],
        files={"file": ("capa.png", content, "image/png")},
    )
    assert uploaded.status_code == 204

    completed = csrf_client.post(f"{file_url}/complete")
    assert completed.status_code == 200
    assert completed.json()["status"] == "ready"

    listing = csrf_client.get("/api/files")
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()["items"]] == [ticket["file_id"]]

    updated = csrf_client.patch(
        file_url,
        json={
            "name": "Canção editada.png",
            "description": "Teste de integração",
            "tags": ["integracao"],
        },
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Canção editada.png"
    assert updated.json()["description"] == "Teste de integração"
    assert updated.json()["tags"] == ["integracao"]

    search = csrf_client.get("/api/files", params={"q": "integracao"})
    assert search.status_code == 200
    assert [item["id"] for item in search.json()["items"]] == [ticket["file_id"]]

    deleted = csrf_client.delete(file_url)
    assert deleted.status_code == 204
    assert csrf_client.get("/api/files").json()["items"] == []
    assert csrf_client.get("/api/users/me/storage").json()["used_bytes"] == 0
