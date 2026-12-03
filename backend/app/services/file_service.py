"""Consultas de mídia restritas ao dono do arquivo."""

from uuid import UUID

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.exceptions import NotFoundError
from app.core.text import build_file_search_text, normalize_search_text
from app.models import MediaObject, Tag, User
from app.schemas.file import FileDetail, FileListQuery, FilePage, FileSummary, VariantRead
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


def get_owned_file(db: Session, owner_id: UUID, file_id: UUID) -> MediaObject:
    media = db.scalar(
        select(MediaObject).where(MediaObject.id == file_id, MediaObject.owner_id == owner_id)
    )
    if media is None:
        raise NotFoundError("Arquivo não encontrado")
    return media


def get_file(db: Session, storage: StorageService, user: User, file_id: UUID) -> FileDetail:
    return file_detail(get_owned_file(db, user.id, file_id), storage)


def file_detail(media: MediaObject, storage: StorageService) -> FileDetail:
    summary = file_summary(media, storage)
    view_url = None
    download_url = None
    variants = []
    default_variant = None

    if media.status != "pending_upload":
        view_url = storage.get_url(media.storage_key)
        download_url = storage.get_url(media.storage_key, download_name=media.original_filename)
        ordered_variants = sorted(
            media.variants, key=lambda variant: min(variant.width, variant.height), reverse=True
        )
        variants = [
            VariantRead(
                label=variant.label,
                width=variant.width,
                height=variant.height,
                size_bytes=variant.size_bytes,
                url=(
                    view_url
                    if variant.storage_key == media.storage_key
                    else storage.get_url(variant.storage_key)
                ),
                is_original=variant.is_original,
            )
            for variant in ordered_variants
        ]
        default_variant = next(
            (variant.label for variant in variants if min(variant.width, variant.height) <= 1080),
            None,
        )

    return FileDetail(
        **summary.model_dump(),
        original_filename=media.original_filename,
        description=media.description,
        genre=media.genre,
        error_code=media.error_code,
        updated_at=media.updated_at,
        processed_at=media.processed_at,
        view_url=view_url,
        download_url=download_url,
        image=media.image,
        video=media.video,
        audio=media.audio,
        variants=variants,
        default_variant=default_variant,
    )
