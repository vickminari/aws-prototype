from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from starlette.responses import Response

from app.core.config import Settings, get_settings
from app.dependencies import get_storage
from app.services.storage import StorageService
from app.services.storage.local import verify_local_upload

router = APIRouter(prefix="/files", tags=["files"])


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

    storage.upload_fileobj(key, file.file, content_type)
    return Response(status_code=204)
