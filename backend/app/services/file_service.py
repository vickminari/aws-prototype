"""Consultas de mídia restritas ao dono do arquivo."""

from uuid import UUID

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.text import build_file_search_text, normalize_search_text
from app.models import MediaObject, Tag, User
from app.schemas.file import FileListQuery, FilePage, FileSummary
from app.services.storage import StorageService

FILE_ORDER = {
    "recent": MediaObject.created_at.desc(),
    "name": func.lower(MediaObject.name).asc(),
    "size": MediaObject.size_bytes.desc(),
}


def list_files(db: Session, storage: StorageService, user: User, query: FileListQuery) -> FilePage:
    statement = select(MediaObject).where(
        MediaObject.owner_id == user.id, MediaObject.status != "pending_upload"
    )
    if query.type is not None:
        statement = statement.where(MediaObject.media_type == query.type)
    if query.tag is not None:
        statement = statement.where(MediaObject.tags.any(Tag.name == query.tag))

    search = normalize_search_text(query.q or "")
    if search:
        matches = MediaObject.search_text.contains(search, autoescape=True)
        legacy_ids = _matching_unindexed_ids(db, statement, search)
        if legacy_ids:
            matches = or_(matches, MediaObject.id.in_(legacy_ids))
        statement = statement.where(matches)

    total = (
        db.scalar(
            select(func.count()).select_from(statement.with_only_columns(MediaObject.id).subquery())
        )
        or 0
    )
    offset = (query.page - 1) * query.page_size
    if offset >= total:
        return FilePage(items=[], total=total, page=query.page, page_size=query.page_size)

    page = (
        statement.options(
            joinedload(MediaObject.video),
            joinedload(MediaObject.audio),
            selectinload(MediaObject.tags),
        )
        .order_by(FILE_ORDER[query.sort], MediaObject.id)
        .offset(offset)
        .limit(query.page_size)
    )
    return FilePage(
        items=[file_summary(media, storage) for media in db.scalars(page)],
        total=total,
        page=query.page,
        page_size=query.page_size,
    )


def _matching_unindexed_ids(
    db: Session, statement: Select[tuple[MediaObject]], search: str
) -> list[UUID]:
    # Uploads anteriores à busca têm search_text vazio. Use a mesma normalização
    # sem alterar o arquivo numa requisição GET.
    unindexed = (
        statement.where(MediaObject.search_text == "")
        .options(selectinload(MediaObject.tags))
        .execution_options(yield_per=500)
    )
    return [
        media.id
        for media in db.scalars(unindexed)
        if search
        in build_file_search_text(media.name, media.description, (tag.name for tag in media.tags))
    ]


def file_summary(media: MediaObject, storage: StorageService) -> FileSummary:
    metadata = media.video or media.audio
    return FileSummary(
        id=media.id,
        name=media.name,
        media_type=media.media_type,
        mime_type=media.mime_type,
        size_bytes=media.size_bytes,
        status=media.status,
        thumbnail_url=storage.get_url(media.thumbnail_key) if media.thumbnail_key else None,
        duration_seconds=metadata.duration_seconds if metadata is not None else None,
        tags=[tag.name for tag in media.tags],
        created_at=media.created_at,
    )
