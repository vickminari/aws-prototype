"""Upload initialization, completion and local-storage form routes."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    FileTooLargeError,
    NotFoundError,
    QuotaExceededError,
    UnsupportedFileError,
    UploadMissingError,
    UploadNotPendingError,
)
from app.dependencies import get_current_user, get_db, get_queue, get_storage
from app.models import User
from app.schemas.error import CSRF_FAILURE_RESPONSE, UNAUTHENTICATED_RESPONSE, error_response
from app.schemas.file import FileDetail, UploadInit, UploadTicket
from app.services.queue.memory import MemoryQueue
from app.services.storage import StorageService
from app.services.storage.local import LocalStorageService
from app.services.upload_service import complete_upload, init_upload

router = APIRouter(prefix="/files", tags=["files"])


@router.post(
    "/uploads",
    status_code=201,
    response_model=UploadTicket,
    summary="Inicia um upload e reserva a cota",
    description=(
        "Valida nome, formato e tamanho, reserva a cota do usuário e devolve o POST "
        "pré-assinado do storage. O arquivo é enviado diretamente ao storage."
    ),
    responses={
        201: {"description": "Upload iniciado; ticket de storage emitido"},
        401: UNAUTHENTICATED_RESPONSE,
        403: CSRF_FAILURE_RESPONSE,
        413: error_response("A cota do usuário foi excedida", QuotaExceededError),
        422: {
            "description": "Tamanho, extensão ou tipo declarado inválido",
            "content": {
                "application/json": {
                    "examples": {
                        "large": {
                            "value": {
                                "detail": FileTooLargeError.message,
                                "code": FileTooLargeError.code,
                            }
                        },
                        "unsupported": {
                            "value": {
                                "detail": UnsupportedFileError.message,
                                "code": UnsupportedFileError.code,
                            }
                        },
                    }
                }
            },
        },
    },
)
def create_upload(
    payload: UploadInit,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> UploadTicket:
    return init_upload(db, storage, current_user, payload, settings)


@router.post(
    "/{file_id}/complete",
    response_model=FileDetail,
    summary="Valida e conclui um upload",
    description=(
        "Confirma que o arquivo pertence ao usuário, verifica o objeto e seu conteúdo. "
        "Imagens são processadas antes da resposta; áudio e vídeo são enviados para a fila."
    ),
    responses={
        200: {"description": "Imagem processada e pronta"},
        202: {"description": "Arquivo de áudio ou vídeo aceito para processamento"},
        401: UNAUTHENTICATED_RESPONSE,
        403: CSRF_FAILURE_RESPONSE,
        404: error_response("Arquivo não encontrado", NotFoundError),
        409: {
            "description": "Upload ausente ou não está mais pendente",
            "content": {
                "application/json": {
                    "examples": {
                        "missing": {
                            "value": {
                                "detail": UploadMissingError.message,
                                "code": UploadMissingError.code,
                            }
                        },
                        "not_pending": {
                            "value": {
                                "detail": UploadNotPendingError.message,
                                "code": UploadNotPendingError.code,
                            }
                        },
                    }
                }
            },
        },
        422: error_response("Tipo de arquivo não suportado", UnsupportedFileError),
    },
)
def complete(
    file_id: UUID,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage),
    queue: MemoryQueue = Depends(get_queue),
    settings: Settings = Depends(get_settings),
) -> FileDetail:
    result = complete_upload(db, storage, queue, current_user, file_id, settings)
    response.status_code = result.status_code
    return result.file


@router.post(
    "/_local-upload",
    status_code=204,
    response_class=Response,
    include_in_schema=False,
)
async def local_upload(
    request: Request, storage: StorageService = Depends(get_storage)
) -> Response:
    """Receive a signed local-storage form without cookies or a CSRF header."""
    if not isinstance(storage, LocalStorageService):
        raise HTTPException(status_code=404, detail="Not found")

    form = await request.form()
    try:
        uploaded_file = form.get("file")
        if not isinstance(uploaded_file, StarletteUploadFile):
            raise HTTPException(status_code=422, detail="Missing file")
        fields = {
            key: value
            for key, value in form.multi_items()
            if key != "file" and isinstance(value, str)
        }
        try:
            storage.accept_local_upload(fields, uploaded_file.file)
        except OverflowError as exc:
            raise HTTPException(status_code=413, detail="File exceeds upload ticket limit") from exc
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Invalid upload ticket") from exc
    finally:
        await form.close()
    return Response(status_code=204)
