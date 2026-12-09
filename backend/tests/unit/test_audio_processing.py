"""Processamento de áudio com ffprobe/FFmpeg de verdade (issue #74).

Os áudios são gerados no próprio teste com `ffmpeg -f lavfi -i sine` e a capa com Pillow
(nenhuma mídia versionada). Sem FFmpeg/ffprobe instalados, os testes são pulados.
"""

import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from app.core.exceptions import InvalidMediaError
from app.services.processing import audio

pytestmark = [
    pytest.mark.ffmpeg,
    pytest.mark.skipif(
        shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
        reason="FFmpeg/ffprobe não instalados: testes de áudio pulados",
    ),
]

# extensão, encoder, codec que o ffprobe informa, taxa de amostragem usada no teste
FORMATS = [
    ("mp3", "libmp3lame", "mp3", 44100),
    ("wav", "pcm_s16le", "pcm_s16le", 48000),
    ("ogg", "libvorbis", "vorbis", 22050),
    ("flac", "flac", "flac", 96000),
]


def _make_audio(
    path: Path,
    encoder: str,
    *,
    sample_rate: int = 44100,
    channels: int = 2,
    duration: float = 1,
    cover: Path | None = None,
) -> Path:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi"]
    cmd += ["-i", f"sine=frequency=440:sample_rate={sample_rate}:duration={duration}"]
    if cover is not None:
        cmd += ["-i", str(cover), "-map", "0:a", "-map", "1:v", "-c:v", "copy"]
        cmd += ["-disposition:v:0", "attached_pic"]
    cmd += ["-ac", str(channels), "-c:a", encoder, str(path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)
    return path


def _make_cover(path: Path, size: tuple[int, int] = (640, 480)) -> Path:
    Image.new("RGB", size, (200, 30, 30)).save(path, "JPEG")
    return path


@pytest.fixture
def output_dir(tmp_path: Path) -> Path:
    path = tmp_path / "out"
    path.mkdir()
    return path


@pytest.mark.parametrize("channels", [1, 2], ids=["mono", "estereo"])
@pytest.mark.parametrize(
    ("extension", "encoder", "codec", "sample_rate"), FORMATS, ids=[f[0] for f in FORMATS]
)
def test_properties_match_the_generated_audio(
    tmp_path, output_dir, extension, encoder, codec, sample_rate, channels
):
    source = _make_audio(
        tmp_path / f"som.{extension}", encoder, sample_rate=sample_rate, channels=channels
    )

    result = audio.process_audio(source, output_dir)

    properties = result.properties
    assert properties.duration_seconds == pytest.approx(1.0, abs=0.1)
    assert properties.sample_rate == sample_rate
    assert properties.channels == channels
    assert properties.codec == codec
    assert properties.bitrate is not None and properties.bitrate > 0
    assert result.thumbnail_path is None


def test_original_is_played_as_is_without_generated_files(tmp_path, output_dir):
    source = _make_audio(tmp_path / "som.ogg", "libvorbis")
    original = source.read_bytes()

    audio.process_audio(source, output_dir)

    assert list(output_dir.iterdir()) == []
    assert source.read_bytes() == original


@pytest.mark.parametrize(("extension", "encoder"), [("mp3", "libmp3lame"), ("flac", "flac")])
def test_embedded_cover_becomes_a_320px_jpeg_thumbnail(tmp_path, output_dir, extension, encoder):
    cover = _make_cover(tmp_path / "capa.jpg")
    source = _make_audio(tmp_path / f"com_capa.{extension}", encoder, cover=cover)

    result = audio.process_audio(source, output_dir)

    assert result.thumbnail_path == output_dir / "thumb.jpg"
    with Image.open(result.thumbnail_path) as thumbnail:
        assert thumbnail.format == "JPEG"
        assert thumbnail.size == (320, 240)
    assert result.properties.codec == extension


def test_small_cover_is_not_upscaled(tmp_path, output_dir):
    cover = _make_cover(tmp_path / "capa.jpg", (200, 200))
    source = _make_audio(tmp_path / "capa_pequena.mp3", "libmp3lame", cover=cover)

    result = audio.process_audio(source, output_dir)

    with Image.open(result.thumbnail_path) as thumbnail:
        assert thumbnail.size == (200, 200)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("quebrado.flac", b"fLaC" + b"lixo" * 100),
        ("quebrado.mp3", b"\x00" * 512),
        ("texto.ogg", b"isto nao e um audio"),
    ],
)
def test_corrupted_audio_raises_invalid_media(tmp_path, output_dir, name, content):
    source = tmp_path / name
    source.write_bytes(content)

    with pytest.raises(InvalidMediaError):
        audio.process_audio(source, output_dir)
