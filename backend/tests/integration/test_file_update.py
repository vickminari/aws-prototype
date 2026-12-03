from uuid import uuid4

import pytest

from app.models import Tag


def test_patch_file_updates_only_sent_fields(csrf_client, auth_user, media_factory, db_session):
    media = media_factory(
        auth_user,
        status="ready",
        media_type="audio",
        extension="mp3",
        mime_type="audio/mpeg",
        name="Original.mp3",
        original_filename="Original.mp3",
        description="Gravado ao vivo",
        tags=[Tag(owner_id=auth_user.id, name="show")],
    )

    response = csrf_client.patch(f"/api/files/{media.id}", json={"genre": "jazz"})

    assert response.status_code == 200
    data = response.json()
    assert data["genre"] == "jazz"
    assert data["name"] == data["original_filename"] == "Original.mp3"
    assert data["description"] == "Gravado ao vivo"
    assert data["tags"] == ["show"]
    db_session.refresh(media)
    assert media.genre == "jazz"


def test_patch_file_rebuilds_search_after_editing_metadata(csrf_client, auth_user, media_factory):
    media = media_factory(
        auth_user,
        status="ready",
        name="Antigo.jpg",
        original_filename="Antigo.jpg",
        description="Descrição anterior",
        search_text="antigo.jpg descricao anterior",
    )

    response = csrf_client.patch(
        f"/api/files/{media.id}",
        json={"name": "Canção.jpg", "description": "Férias no litoral", "tags": ["Verão"]},
    )

    assert response.status_code == 200
    assert response.json()["original_filename"] == "Antigo.jpg"
    for term in ("cancao", "ferias", "verao"):
        result = csrf_client.get("/api/files", params={"q": term})
        assert result.status_code == 200
        assert [item["id"] for item in result.json()["items"]] == [str(media.id)]

    for term in ("antigo", "anterior"):
        result = csrf_client.get("/api/files", params={"q": term})
        assert result.status_code == 200
        assert result.json()["items"] == []


def test_patch_file_replaces_tags_and_reuses_only_owned_tags(
    csrf_client, auth_user, media_factory, user_factory, db_session
):
    other_user = user_factory()
    owned_tag = Tag(owner_id=auth_user.id, name="show")
    foreign_tag = Tag(owner_id=other_user.id, name="música")
    media_factory(auth_user, status="ready", tags=[owned_tag])
    other_media = media_factory(other_user, status="ready", tags=[foreign_tag])
    media = media_factory(
        auth_user, status="ready", tags=[Tag(owner_id=auth_user.id, name="rascunho")]
    )

    response = csrf_client.patch(
        f"/api/files/{media.id}", json={"tags": [" Show ", "show", "Música"]}
    )

    assert response.status_code == 200
    assert sorted(response.json()["tags"]) == ["música", "show"]
    db_session.expire_all()
    tags = {tag.name: tag for tag in media.tags}
    assert set(tags) == {"show", "música"}
    assert tags["show"].id == owned_tag.id
    assert tags["música"].owner_id == auth_user.id
    assert [tag.id for tag in other_media.tags] == [foreign_tag.id]
    assert media.search_text == "praia.jpg show musica"

    cleared = csrf_client.patch(f"/api/files/{media.id}", json={"tags": []})

    assert cleared.status_code == 200
    assert cleared.json()["tags"] == []
    db_session.expire_all()
    assert media.tags == []
    assert media.search_text == "praia.jpg"


@pytest.mark.parametrize(
    "invalid_update", [{"tags": [f"tag-{n}" for n in range(11)]}, {"genre": "rock"}]
)
def test_patch_image_rejects_invalid_metadata(
    csrf_client, auth_user, media_factory, db_session, invalid_update
):
    media = media_factory(auth_user, status="ready", description="Descrição original")

    response = csrf_client.patch(
        f"/api/files/{media.id}", json={"description": "Não deve mudar", **invalid_update}
    )

    assert response.status_code == 422
    db_session.refresh(media)
    assert media.description == "Descrição original"
    assert media.genre is None
    assert media.tags == []


def test_patch_file_hides_another_users_file(csrf_client, auth_user, media_factory, db_session):
    media = media_factory(status="ready", name="Original.jpg")
    payload = {"name": "Editado.jpg"}

    response = csrf_client.patch(f"/api/files/{media.id}", json=payload)
    missing = csrf_client.patch(f"/api/files/{uuid4()}", json=payload)

    assert response.status_code == missing.status_code == 404
    assert response.json() == missing.json()
    assert response.json().get("code") == "NOT_FOUND"
    db_session.refresh(media)
    assert media.name == "Original.jpg"
