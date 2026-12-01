"""Propriedades de um áudio e capa embutida (ARQ §5.11, issue #74).

Service puro: recebe o caminho do original e um diretório de saída e devolve um
`AudioResult`. Não acessa S3, fila nem banco; quem envia a capa e grava os metadados é o
`processing_service` (#72).

- Propriedades pelo ffprobe: duração, bitrate, taxa de amostragem, canais e codec.
- O original é reproduzido como está, sem transcodificar: MP3, WAV, OGG e FLAC tocam no
  `<audio>` dos navegadores atuais. Limitação conhecida: OGG/Vorbis não toca no Safari
  antigo (anterior ao 17 no macOS e ao 17.4 no iOS).
- Capa embutida (MP3/FLAC, faixa marcada como `attached_pic`) → `thumb.jpg` com até 320 px
  de largura. A capa é opcional: se a extração falhar, o áudio segue sem miniatura.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.exceptions import InvalidMediaError, MediaProcessingError
from app.services.processing import ffmpeg

THUMBNAIL_NAME = "thumb.jpg"
THUMBNAIL_MAX_WIDTH = 320

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AudioProperties:
    """Propriedades do original para a tabela `audio_metadata`."""

    duration_seconds: float
    bitrate: int | None
    sample_rate: int | None
    channels: int | None
    codec: str | None


@dataclass(frozen=True)
class AudioResult:
    """Resultado do processamento: propriedades e miniatura da capa (`None` se não houver)."""

    properties: AudioProperties
    thumbnail_path: Path | None


def process_audio(input_path: str | Path, output_dir: str | Path) -> AudioResult:
    """Lê as propriedades do áudio e extrai a capa embutida, se houver, para `output_dir`.

    Args:
        input_path: original já baixado para um diretório temporário do job.
        output_dir: onde fica `thumb.jpg`; criado só se houver capa.

    Raises:
        InvalidMediaError: arquivo ilegível, sem faixa de áudio ou sem duração conhecida.
        MediaProcessingError: ffprobe ausente ou acima do tempo limite (pode ser retentada).
    """
    source = Path(input_path)
    data = ffmpeg.probe(source)
    streams = [stream for stream in data.get("streams") or [] if isinstance(stream, dict)]
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if audio_stream is None:
        raise InvalidMediaError("O arquivo não tem faixa de áudio")

    fmt = data.get("format") or {}
    duration = _positive_float(fmt.get("duration")) or _positive_float(audio_stream.get("duration"))
    if duration is None:
        raise InvalidMediaError("Duração do áudio desconhecida")
    properties = AudioProperties(
        duration_seconds=duration,
        bitrate=_positive_int(fmt.get("bit_rate")) or _positive_int(audio_stream.get("bit_rate")),
        sample_rate=_positive_int(audio_stream.get("sample_rate")),
        channels=_positive_int(audio_stream.get("channels")),
        codec=_text(audio_stream.get("codec_name")),
    )

    cover = next(
        (
            stream
            for stream in streams
            if stream.get("codec_type") == "video"
            and (stream.get("disposition") or {}).get("attached_pic")
        ),
        None,
    )
    thumbnail_path = None
    if cover is not None:
        thumbnail_path = Path(output_dir) / THUMBNAIL_NAME
        if source.resolve() == thumbnail_path.resolve():
            raise InvalidMediaError("O original e a miniatura precisam de caminhos distintos")
        thumbnail_path = _extract_cover(
            source, _positive_int(cover.get("index")) or 0, thumbnail_path
        )
    return AudioResult(properties, thumbnail_path)


def _extract_cover(source: Path, stream_index: int, thumbnail_path: Path) -> Path | None:
    thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        ffmpeg.run(
            [
                *ffmpeg.input_args(source),
                "-map",
                f"0:{stream_index}",
                "-frames:v",
                "1",
                "-vf",
                f"scale='min({THUMBNAIL_MAX_WIDTH},iw)':-2",
                "-q:v",
                "3",
                "-update",
                "1",
                str(thumbnail_path),
            ]
        )
    except MediaProcessingError:
        logger.warning("Capa embutida ilegível; o áudio segue sem miniatura")
        thumbnail_path.unlink(missing_ok=True)
        return None
    return thumbnail_path


def _positive_int(value: Any) -> int | None:
    number = _positive_float(value)
    return int(number) if number is not None else None


def _positive_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number < float("inf") else None


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None
