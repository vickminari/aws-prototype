"""Media management and direct upload routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    FileTooLargeError,
    InvalidFileGenreError,
    NotFoundError,
    QuotaExceededError,
    UnsupportedFileError,
    UploadMissingError,
    UploadNotPendingError,
)
from app.dependencies import get_current_user, get_db, get_queue, get_storage
from app.models import User
from app.schemas.error import (
    CSRF_FAILURE_RESPONSE,
    UNAUTHENTICATED_RESPONSE,
    ErrorRead,
    ValidationErrorRead,
    error_response,
)
from app.schemas.file import (
    FileDetail,
    FileListQuery,
    FilePage,
    FileUpdate,
    UploadInit,
    UploadTicket,
)
from app.services.file_service import delete_file, get_file, list_files, update_file
from app.services.queue.memory import MemoryQueue
from app.services.storage import StorageService
from app.services.upload_service import complete_upload, init_upload

router = APIRouter(prefix="/files", tags=["files"])


@router.get(
    "",
    response_model=FilePage,
    summary="Lista os arquivos do usuário",
    responses={401: UNAUTHENTICATED_RESPONSE},
)
def list_user_files(
    query: Annotated[FileListQuery, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage),
) -> FilePage:
    return list_files(db, storage, current_user, query)


@router.get(
    "/{file_id}",
    response_model=FileDetail,
    summary="Retorna os detalhes de um arquivo do usuário",
    responses={
        401: UNAUTHENTICATED_RESPONSE,
        404: error_response("Arquivo não encontrado", NotFoundError),
    },
)
def get_user_file(
    file_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage),
) -> FileDetail:
    return get_file(db, storage, current_user, file_id)


@router.patch(
    "/{file_id}",
    response_model=FileDetail,
    summary="Atualiza os metadados de um arquivo do usuário",
    responses={
        401: UNAUTHENTICATED_RESPONSE,
        403: CSRF_FAILURE_RESPONSE,
        404: error_response("Arquivo não encontrado", NotFoundError),
        422: {
            **error_response(
                "Metadados inválidos ou gênero informado para uma imagem", InvalidFileGenreError
            ),
            "model": ErrorRead | ValidationErrorRead,
        },
    },
)
def update_user_file(
    file_id: UUID,
    payload: FileUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage),
) -> FileDetail:
    return update_file(db, storage, current_user, file_id, payload)


@router.delete(
    "/{file_id}",
    status_code=204,
    summary="Exclui um arquivo do usuário e devolve sua cota",
    responses={
        401: UNAUTHENTICATED_RESPONSE,
        403: CSRF_FAILURE_RESPONSE,
        404: error_response("Arquivo não encontrado", NotFoundError),
    },
)
def delete_user_file(
    file_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage),
) -> Response:
    delete_file(db, storage, current_user, file_id)
    return Response(status_code=204)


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
