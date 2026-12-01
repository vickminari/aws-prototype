"""Propriedades, miniatura e versões de reprodução de um vídeo (ADR-023, issue #73).

Service puro: recebe o caminho do original e um diretório de saída e devolve um
`VideoResult` com as propriedades, a miniatura e as versões geradas. Não acessa S3, fila
nem banco; quem envia os arquivos e grava os metadados é o `processing_service` (#72).

Regras (ARQ §5.11), com `s` = lado menor do original:
- `s` ≤ 1080 e original compatível com o navegador: o próprio original é a versão de
  topo (`is_original`, sem cópia); incompatível: MP4 H.264/AAC na resolução nativa;
- `s` > 1080: o original fica só para download;
- para cada alvo 1080/720/480 menor que `s`: MP4 escalado pelo lado menor (sem upscale);
- todas as versões transcodificadas saem de uma única decodificação (`split`);
- `default_variant` = maior versão (todas têm `s` ≤ 1080).
"""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from app.core.exceptions import InvalidMediaError, VideoTooLongError
from app.services.processing import ffmpeg

TARGET_SIDES = (1080, 720, 480)
MAX_PLAYBACK_SIDE = 1080
THUMBNAIL_NAME = "thumb.jpg"
THUMBNAIL_MAX_WIDTH = 320

_BROWSER_CONTAINERS = {"mp4", "mov", "webm"}
_BROWSER_VIDEO_CODECS = {"h264", "vp8", "vp9", "av1"}
_BROWSER_AUDIO_CODECS = {"aac", "mp3", "opus", "vorbis"}
_BROWSER_PIXEL_FORMAT = "yuv420p"
_ENCODE_ARGS = [
    "-c:v",
    "libx264",
    "-preset",
    "veryfast",
    "-crf",
    "23",
    "-pix_fmt",
    "yuv420p",
    "-c:a",
    "aac",
    "-b:a",
    "128k",
    "-movflags",
    "+faststart",
]


@dataclass(frozen=True)
class VideoProperties:
    """Propriedades do original para a tabela `video_metadata`.

    `width` e `height` são as dimensões exibidas (já considerando a rotação do celular).
    """

    duration_seconds: float
    width: int
    height: int
    fps: float | None
    video_codec: str | None
    audio_codec: str | None
    bitrate: int | None
    container: str | None


@dataclass(frozen=True)
class VideoVariant:
    """Versão de reprodução para a tabela `media_variants`.

    `path` é o arquivo gerado em `output_dir` (`{label}.mp4`) ou, se `is_original`,
    o próprio original (não precisa ser enviado de novo ao storage).
    """

    label: str
    width: int
    height: int
    path: Path
    size_bytes: int
    is_original: bool


@dataclass(frozen=True)
class VideoResult:
    """Resultado do processamento: propriedades, miniatura e versões (maior primeiro)."""

    properties: VideoProperties
    thumbnail_path: Path
    variants: tuple[VideoVariant, ...]
    default_variant: str | None


@dataclass(frozen=True)
class _Probe:
    properties: VideoProperties
    stream_index: int
    browser_compatible: bool


@dataclass(frozen=True)
class _PlannedVariant:
    label: str
    width: int
    height: int
    is_original: bool


def process_video(
    input_path: str | Path, output_dir: str | Path, *, max_duration_seconds: float
) -> VideoResult:
    """Lê as propriedades do vídeo e gera a miniatura e as versões em `output_dir`.

    Args:
        input_path: original já baixado para um diretório temporário do job.
        output_dir: onde ficam `thumb.jpg` e `{label}.mp4`; criado se não existir.
        max_duration_seconds: limite de duração (`VIDEO_MAX_DURATION_SECONDS`).

    Raises:
        VideoTooLongError: duração acima do limite (nada é gerado).
        InvalidMediaError: arquivo ilegível, sem faixa de vídeo ou sem duração conhecida.
        MediaProcessingError: falha ou timeout do FFmpeg (pode ser retentada).
    """
    source = Path(input_path)
    output = Path(output_dir)
    probe = _read_probe(ffmpeg.probe(source))
    properties = probe.properties
    if properties.duration_seconds > max_duration_seconds:
        raise VideoTooLongError()

    plan = _plan_variants(properties, probe.browser_compatible)
    paths = {variant.label: _variant_path(variant, source, output) for variant in plan}
    thumbnail_path = output / THUMBNAIL_NAME
    encoded = [variant for variant in plan if not variant.is_original]
    outputs = [thumbnail_path, *(paths[variant.label] for variant in encoded)]
    if source.resolve() in {path.resolve() for path in outputs}:
        raise InvalidMediaError("O original e os arquivos gerados precisam de caminhos distintos")

    output.mkdir(parents=True, exist_ok=True)
    _make_thumbnail(source, probe.stream_index, thumbnail_path)
    if encoded:
        _encode(source, probe.stream_index, [(v, paths[v.label]) for v in encoded])

    variants = tuple(
        VideoVariant(
            label=variant.label,
            width=variant.width,
            height=variant.height,
            path=paths[variant.label],
            size_bytes=paths[variant.label].stat().st_size,
            is_original=variant.is_original,
        )
        for variant in plan
    )
    default_variant = variants[0].label if variants else None
    return VideoResult(properties, thumbnail_path, variants, default_variant)


def _variant_path(variant: _PlannedVariant, source: Path, output: Path) -> Path:
    return source if variant.is_original else output / f"{variant.label}.mp4"


def _read_probe(data: dict[str, Any]) -> _Probe:
    streams = [stream for stream in data.get("streams") or [] if isinstance(stream, dict)]
    video_stream = next(
        (
            stream
            for stream in streams
            if stream.get("codec_type") == "video"
            and not (stream.get("disposition") or {}).get("attached_pic")
        ),
        None,
    )
    if video_stream is None:
        raise InvalidMediaError("O arquivo não tem faixa de vídeo")
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    width = _positive_int(video_stream.get("width"))
    height = _positive_int(video_stream.get("height"))
    if width is None or height is None:
        raise InvalidMediaError("Resolução do vídeo desconhecida")
    if _rotation(video_stream) % 180 == 90:
        width, height = height, width

    fmt = data.get("format") or {}
    duration = _positive_float(fmt.get("duration")) or _positive_float(video_stream.get("duration"))
    if duration is None:
        raise InvalidMediaError("Duração do vídeo desconhecida")

    container = fmt.get("format_name") if isinstance(fmt.get("format_name"), str) else None
    video_codec = _text(video_stream.get("codec_name"))
    audio_codec = _text(audio_stream.get("codec_name")) if audio_stream else None
    properties = VideoProperties(
        duration_seconds=duration,
        width=width,
        height=height,
        fps=_frame_rate(video_stream.get("avg_frame_rate")),
        video_codec=video_codec,
        audio_codec=audio_codec,
        bitrate=_positive_int(fmt.get("bit_rate")),
        container=container,
    )
    compatible = (
        bool(set((container or "").split(",")) & _BROWSER_CONTAINERS)
        and video_codec in _BROWSER_VIDEO_CODECS
        and video_stream.get("pix_fmt") == _BROWSER_PIXEL_FORMAT
        and (audio_stream is None or audio_codec in _BROWSER_AUDIO_CODECS)
    )
    index = _positive_int(video_stream.get("index"))
    return _Probe(properties, index or 0, compatible)


def _plan_variants(properties: VideoProperties, compatible: bool) -> list[_PlannedVariant]:
    width, height = properties.width, properties.height
    smaller_side = min(width, height)
    plan = []
    if smaller_side <= MAX_PLAYBACK_SIDE:
        if compatible:
            plan.append(_PlannedVariant(f"{smaller_side}p", width, height, True))
        else:
            plan.append(
                _PlannedVariant(f"{smaller_side}p", width - width % 2, height - height % 2, False)
            )
    for target in TARGET_SIDES:
        if target < smaller_side:
            plan.append(_PlannedVariant(f"{target}p", *_scaled(width, height, target), False))
    return plan


def _scaled(width: int, height: int, target: int) -> tuple[int, int]:
    """Escala pelo lado menor até `target`, mantendo a proporção e dimensões pares."""
    if width >= height:
        return _even(width * target / height), target
    return target, _even(height * target / width)


def _make_thumbnail(source: Path, stream_index: int, thumbnail_path: Path) -> None:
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


def _encode(source: Path, stream_index: int, targets: list[tuple[_PlannedVariant, Path]]) -> None:
    """Gera todas as versões numa só execução: decodifica uma vez e divide com `split`."""
    count = len(targets)
    split = f"[0:{stream_index}]split={count}" + "".join(f"[s{i}]" for i in range(count))
    scales = [f"[s{i}]scale={v.width}:{v.height}[v{i}]" for i, (v, _) in enumerate(targets)]
    args = [*ffmpeg.input_args(source), "-filter_complex", ";".join([split, *scales])]
    for i, (_, path) in enumerate(targets):
        args += ["-map", f"[v{i}]", "-map", "0:a:0?", *_ENCODE_ARGS, str(path)]
    ffmpeg.run(args)


def _rotation(stream: dict[str, Any]) -> int:
    for side_data in stream.get("side_data_list") or []:
        if isinstance(side_data, dict) and "rotation" in side_data:
            return _int(side_data["rotation"]) % 360
    return _int((stream.get("tags") or {}).get("rotate")) % 360


def _frame_rate(value: Any) -> float | None:
    try:
        rate = Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None
    return float(rate) if rate > 0 else None


def _even(value: float) -> int:
    return max(2, round(value / 2) * 2)


def _int(value: Any) -> int:
    try:
        return round(float(value))
    except (TypeError, ValueError):
        return 0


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
