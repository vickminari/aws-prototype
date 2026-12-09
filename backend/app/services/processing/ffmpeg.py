"""Chamadas ao FFmpeg e ao ffprobe por `subprocess` (ARQ §5.11, issue #73).

Sempre com lista de argumentos (nunca `shell=True`), timeout e stderr capturado. A entrada
só pode ser um arquivo local de um dos formatos aceitos no upload: `-protocol_whitelist file`
e `-format_whitelist` impedem que um arquivo malicioso leve o FFmpeg a abrir URLs ou
playlists (HLS, concat) apontando para outros arquivos.

Erros viram exceções de domínio:
- arquivo que o ffprobe não consegue ler → `InvalidMediaError` (permanente);
- FFmpeg ausente, timeout ou falha na codificação → `MediaProcessingError` (retentável).
"""

import json
import logging
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from app.core.exceptions import InvalidMediaError, MediaProcessingError

FFPROBE_TIMEOUT_SECONDS = 30
FFMPEG_TIMEOUT_SECONDS = 900
# Demuxers dos formatos aceitos no upload (ARQ §5.11): MP4/MOV, AVI, WebM e os áudios
ALLOWED_INPUT_FORMATS = ",".join(
    ["mov", "mp4", "m4a", "3gp", "3g2", "mj2", "avi", "matroska", "webm"]
    + ["mp3", "wav", "ogg", "flac"]
)
_INPUT_OPTIONS = ("-protocol_whitelist", "file", "-format_whitelist", ALLOWED_INPUT_FORMATS)
_STDERR_LOG_CHARS = 1000

logger = logging.getLogger(__name__)


def is_available() -> bool:
    """Indica se `ffmpeg` e `ffprobe` estão no PATH."""
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def input_args(path: str | Path) -> list[str]:
    """Argumentos de entrada do `ffmpeg`, restritos a um arquivo local de formato aceito."""
    return [*_INPUT_OPTIONS, "-i", _file_url(path)]


def probe(path: str | Path) -> dict[str, Any]:
    """Roda `ffprobe -show_format -show_streams` e devolve o JSON.

    Raises:
        InvalidMediaError: o ffprobe não reconheceu o arquivo ou devolveu JSON inválido.
        MediaProcessingError: ffprobe ausente ou acima de `FFPROBE_TIMEOUT_SECONDS`.
    """
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        *_INPUT_OPTIONS,
        _file_url(path),
    ]
    result = _execute(cmd, FFPROBE_TIMEOUT_SECONDS)
    if result.returncode != 0:
        _log_stderr("ffprobe", result.stderr)
        raise InvalidMediaError()
    try:
        data = json.loads(result.stdout)
    except ValueError as exc:
        raise InvalidMediaError() from exc
    if not isinstance(data, dict):
        raise InvalidMediaError()
    return data


def run(args: Sequence[str], *, timeout: float = FFMPEG_TIMEOUT_SECONDS) -> None:
    """Roda `ffmpeg` com os argumentos dados (entrada, filtros e saídas).

    Raises:
        MediaProcessingError: ffmpeg ausente, timeout ou código de saída diferente de 0.
    """
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args]
    result = _execute(cmd, timeout)
    if result.returncode != 0:
        _log_stderr("ffmpeg", result.stderr)
        raise MediaProcessingError()


def extract_frame(
    source: str | Path, stream_index: int, output_path: str | Path, *, max_width: int
) -> None:
    """Salva o 1º quadro da faixa `stream_index` como JPEG com até `max_width` px de largura.

    Usado na miniatura do vídeo e na capa embutida do áudio. Imagens menores não são ampliadas.

    Raises:
        MediaProcessingError: ffmpeg ausente, timeout ou falha ao decodificar o quadro.
    """
    run(
        [
            *input_args(source),
            "-map",
            f"0:{stream_index}",
            "-frames:v",
            "1",
            "-vf",
            f"scale='min({max_width},iw)':-2",
            "-q:v",
            "3",
            "-update",
            "1",
            str(output_path),
        ]
    )


# Valores do JSON do ffprobe podem faltar, vir como texto ou como "N/A"
def positive_float(value: Any) -> float | None:
    """Converte para `float`; ausente, inválido, zero, negativo ou infinito vira `None`."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number < float("inf") else None


def positive_int(value: Any) -> int | None:
    """Como `positive_float`, truncado para `int`."""
    number = positive_float(value)
    return int(number) if number is not None else None


def optional_text(value: Any) -> str | None:
    """Texto sem espaços nas pontas; vazio ou não-texto vira `None`."""
    return value.strip() or None if isinstance(value, str) else None


def _file_url(path: str | Path) -> str:
    # "file:" impede que um nome começando com "-" vire opção ou seja lido como outro protocolo
    return f"file:{Path(path).resolve()}"


def _execute(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        logger.warning("%s passou de %s s", cmd[0], timeout)
        raise MediaProcessingError(f"{cmd[0]} passou do tempo limite") from exc
    except OSError as exc:
        logger.error("Não foi possível executar %s: %s", cmd[0], exc)
        raise MediaProcessingError(f"{cmd[0]} não está disponível") from exc


def _log_stderr(program: str, stderr: bytes | None) -> None:
    text = (stderr or b"").decode("utf-8", errors="replace").strip()
    logger.warning("%s falhou: %s", program, text[-_STDERR_LOG_CHARS:])
