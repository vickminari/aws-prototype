from datetime import UTC, datetime

import pytest

from app.models import Tag


def test_list_files_only_shows_owned_files_with_completed_uploads(
    client, auth_user, user_factory, media_factory
):
    own_file = media_factory(auth_user, status="ready")
    media_factory(auth_user, status="pending_upload")
    media_factory(user_factory(), status="ready")

    response = client.get("/api/files")

    assert response.status_code == 200
    data = response.json()
    assert [item["id"] for item in data["items"]] == [str(own_file.id)]
    assert (data["total"], data["page"], data["page_size"]) == (1, 1, 24)


@pytest.mark.parametrize("query", ["CANCAO", "verao", "musica"])
def test_list_files_searches_name_description_and_tags(client, auth_user, media_factory, query):
    match = media_factory(
        auth_user,
        status="ready",
        name="Canção.jpg",
        description="Verão na praia",
        tags=[Tag(owner_id=auth_user.id, name="música")],
        search_text="cancao.jpg verao na praia musica",
    )
    media_factory(auth_user, status="ready", search_text="praia.jpg")

    response = client.get("/api/files", params={"q": query})

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [str(match.id)]


def test_list_files_finds_upload_created_before_search_existed(client, auth_user, media_factory):
    legacy_file = media_factory(
        auth_user,
        status="ready",
        name="Canção.jpg",
        original_filename="Canção.jpg",
        search_text="",
    )

    response = client.get("/api/files", params={"q": "cancao"})

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [str(legacy_file.id)]


def test_list_files_combines_type_tag_and_search(client, auth_user, media_factory):
    exact_tag = Tag(owner_id=auth_user.id, name="viagem")
    similar_tag = Tag(owner_id=auth_user.id, name="viagens")
    match = media_factory(
        auth_user, status="ready", search_text="praia.jpg viagem", tags=[exact_tag]
    )
    media_factory(
        auth_user,
        status="ready",
        media_type="video",
        name="praia.mp4",
        extension="mp4",
        mime_type="video/mp4",
        search_text="praia.mp4 viagem",
        tags=[exact_tag],
    )
    media_factory(auth_user, status="ready", search_text="praia.jpg viagens", tags=[similar_tag])
    media_factory(
        auth_user,
        status="ready",
        name="campo.jpg",
        search_text="campo.jpg viagem",
        tags=[exact_tag],
    )

    response = client.get("/api/files", params={"type": "image", "q": "praia", "tag": "viagem"})

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [str(match.id)]


@pytest.mark.parametrize(
    ("sort", "expected_name"), [(None, "a.jpg"), ("name", "c.jpg"), ("size", "b.jpg")]
)
def test_list_files_sorts_before_paginating(client, auth_user, media_factory, sort, expected_name):
    for day, name, size in [(1, "a.jpg", 300), (2, "c.jpg", 200), (3, "b.jpg", 100)]:
        media_factory(
            auth_user,
            status="ready",
            name=name,
            size_bytes=size,
            created_at=datetime(2026, 11, day, tzinfo=UTC),
        )
    params = {"page": 2, "page_size": 2}
    if sort is not None:
        params["sort"] = sort

    response = client.get("/api/files", params=params)

    assert response.status_code == 200
    data = response.json()
    assert [item["name"] for item in data["items"]] == [expected_name]
    assert (data["total"], data["page"], data["page_size"]) == (3, 2, 2)


def test_list_files_rejects_page_size_above_limit(client, auth_user):
    response = client.get("/api/files", params={"page_size": 51})

    assert response.status_code == 422
