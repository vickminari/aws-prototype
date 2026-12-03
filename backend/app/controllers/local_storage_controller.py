from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session
from starlette.responses import FileResponse, Response

from app.core.config import Settings, get_settings
from app.core.exceptions import NotFoundError
from app.dependencies import get_current_user, get_db, get_storage
from app.models import MediaObject, MediaVariant, User
from app.services.storage import StorageService
from app.services.storage.keys import original_upload_key
from app.services.storage.local import LocalStorageService, verify_local_upload

router = APIRouter(prefix="/files", tags=["files"])
read_router = APIRouter(prefix="/media", include_in_schema=False)


@read_router.get("/{key:path}")
@read_router.head("/{key:path}")
def read_local_media(
    key: str,
    download: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageService = Depends(get_storage),
) -> FileResponse:
    if not isinstance(storage, LocalStorageService):
        raise NotFoundError("Arquivo não encontrado")

    filename = None
    if key != current_user.profile_image_key:
        media = db.execute(
            select(MediaObject.storage_key, MediaObject.original_filename).where(
                MediaObject.owner_id == current_user.id,
                MediaObject.status != "pending_upload",
                or_(
                    MediaObject.storage_key == key,
                    MediaObject.thumbnail_key == key,
                    MediaObject.variants.any(MediaVariant.storage_key == key),
                ),
            )
        ).one_or_none()
        if media is None:
            raise NotFoundError("Arquivo não encontrado")
        if key == media.storage_key:
            filename = media.original_filename

    path = storage.path_for_read(key)
    if path is None:
        raise NotFoundError("Arquivo não encontrado")

    return FileResponse(
        path,
        filename=(filename or path.name) if download else None,
        headers={
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/_local-upload",
    status_code=204,
    summary="Recebe um upload pré-assinado no storage local",
)
def upload_local_file(
    key: str = Form(...),
    content_type: str = Form(...),
    max_bytes: str = Form(...),
    expires: str = Form(...),
    signature: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: StorageService = Depends(get_storage),
) -> Response:
    if not verify_local_upload(
        key, content_type, max_bytes, expires, signature, settings.csrf_secret
    ):
        raise HTTPException(status_code=403, detail="Invalid or expired upload ticket")

    if file.content_type != content_type:
        raise HTTPException(status_code=422, detail="Content-Type does not match upload ticket")

    byte_limit = int(max_bytes)
    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    if size < 1:
        raise HTTPException(status_code=422, detail="Uploaded file is empty")
    if size > byte_limit:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds the allowed size")

    # A escrita sem mudança de dados mantém a reserva bloqueada até terminar a gravação local.
    reservation = db.scalar(
        update(MediaObject)
        .where(
            MediaObject.storage_key == original_upload_key(key),
            MediaObject.status == "pending_upload",
        )
        .values(updated_at=MediaObject.updated_at)
        .returning(MediaObject.id)
    )
    if reservation is None:
        db.rollback()
        raise HTTPException(status_code=404, detail="Pending upload not found")
    try:
        storage.upload_fileobj(key, file.file, content_type)
    finally:
        db.rollback()
    return Response(status_code=204)
