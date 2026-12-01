"""Processamento de vídeo com FFmpeg de verdade (ADR-023).

Os clipes são gerados no próprio teste com `ffmpeg -f lavfi` (nenhuma mídia versionada).
Sem FFmpeg/ffprobe instalados, os testes são pulados; o CI instala o FFmpeg.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from app.core.exceptions import InvalidMediaError, VideoTooLongError
from app.services.processing import video

pytestmark = [
    pytest.mark.ffmpeg,
    pytest.mark.skipif(
        shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
        reason="FFmpeg/ffprobe não instalados: testes de vídeo pulados",
    ),
]


def _make_clip(
    path: Path,
    width: int,
    height: int,
    *,
    duration: float = 1,
    audio: bool = True,
    video_codec: str = "libx264",
    audio_codec: str = "aac",
) -> Path:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi"]
    cmd += ["-i", f"testsrc=size={width}x{height}:rate=10:duration={duration}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"]
    cmd += ["-c:v", video_codec, "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", audio_codec]
    cmd += ["-shortest", str(path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)
    return path


def _streams(path: Path) -> dict[str, dict]:
    output = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams"]
        + [str(path)],
        check=True,
        capture_output=True,
        timeout=30,
    ).stdout
    data = json.loads(output)
    streams = {stream["codec_type"]: stream for stream in data["streams"]}
    streams["format"] = data["format"]
    return streams


@pytest.fixture
def output_dir(tmp_path: Path) -> Path:
    path = tmp_path / "out"
    path.mkdir()
    return path


def _by_label(result) -> dict:
    return {variant.label: variant for variant in result.variants}


def _assert_browser_mp4(path: Path, width: int, height: int, *, audio: bool = True) -> None:
    info = _streams(path)
    assert "mp4" in info["format"]["format_name"]
    assert info["video"]["codec_name"] == "h264"
    assert info["video"]["pix_fmt"] == "yuv420p"
    assert (info["video"]["width"], info["video"]["height"]) == (width, height)
    if audio:
        assert info["audio"]["codec_name"] == "aac"
    else:
        assert "audio" not in info


def test_mp4_h264_1080p_keeps_original_as_top_plus_720p_and_480p(tmp_path, output_dir):
    source = _make_clip(tmp_path / "full_hd.mp4", 1920, 1080)

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    variants = _by_label(result)
    assert list(variants) == ["1080p", "720p", "480p"]
    assert variants["1080p"].is_original is True
    assert variants["1080p"].path == source
    assert variants["1080p"].size_bytes == source.stat().st_size
    _assert_browser_mp4(variants["720p"].path, 1280, 720)
    _assert_browser_mp4(variants["480p"].path, 854, 480)
    assert variants["720p"].size_bytes == variants["720p"].path.stat().st_size
    assert result.default_variant == "1080p"


def test_avi_720p_is_transcoded_to_mp4_720p_plus_480p_without_1080p(tmp_path, output_dir):
    source = _make_clip(
        tmp_path / "clip.avi", 1280, 720, video_codec="mpeg4", audio_codec="pcm_s16le"
    )

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    variants = _by_label(result)
    assert list(variants) == ["720p", "480p"]
    assert not any(variant.is_original for variant in result.variants)
    assert variants["720p"].path == output_dir / "720p.mp4"
    _assert_browser_mp4(variants["720p"].path, 1280, 720)
    _assert_browser_mp4(variants["480p"].path, 854, 480)
    assert result.properties.container == "avi"
    assert result.default_variant == "720p"


def test_vertical_1080x1920_counts_as_1080p(tmp_path, output_dir):
    source = _make_clip(tmp_path / "vertical.mp4", 1080, 1920, audio=False)

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    variants = _by_label(result)
    assert list(variants) == ["1080p", "720p", "480p"]
    assert (variants["1080p"].width, variants["1080p"].height) == (1080, 1920)
    assert variants["1080p"].is_original is True
    _assert_browser_mp4(variants["720p"].path, 720, 1280, audio=False)
    _assert_browser_mp4(variants["480p"].path, 480, 854, audio=False)


def test_360p_video_gets_only_its_native_version(tmp_path, output_dir):
    source = _make_clip(tmp_path / "small.mp4", 640, 360)

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert [(v.label, v.width, v.height, v.is_original) for v in result.variants] == [
        ("360p", 640, 360, True)
    ]
    assert result.default_variant == "360p"
    assert sorted(path.name for path in output_dir.iterdir()) == ["thumb.jpg"]


def test_video_without_audio_is_processed(tmp_path, output_dir):
    source = _make_clip(tmp_path / "silent.mp4", 1280, 720, audio=False)

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert result.properties.audio_codec is None
    assert [variant.label for variant in result.variants] == ["720p", "480p"]
    _assert_browser_mp4(_by_label(result)["480p"].path, 854, 480, audio=False)


def test_duration_above_limit_raises_video_too_long(tmp_path, output_dir):
    source = _make_clip(tmp_path / "long.mp4", 320, 240, duration=2, audio=False)

    with pytest.raises(VideoTooLongError):
        video.process_video(source, output_dir, max_duration_seconds=1)

    assert list(output_dir.iterdir()) == []


def test_properties_match_the_generated_clip(tmp_path, output_dir):
    source = _make_clip(tmp_path / "props.mp4", 1280, 720)

    properties = video.process_video(source, output_dir, max_duration_seconds=600).properties

    assert properties.duration_seconds == pytest.approx(1.0, abs=0.2)
    assert (properties.width, properties.height) == (1280, 720)
    assert properties.fps == pytest.approx(10)
    assert properties.video_codec == "h264"
    assert properties.audio_codec == "aac"
    assert properties.bitrate is not None and properties.bitrate > 0
    assert "mp4" in properties.container.split(",")


def test_thumbnail_is_first_frame_jpeg_320px_wide(tmp_path, output_dir):
    source = _make_clip(tmp_path / "thumb.mp4", 1920, 1080, audio=False)

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert result.thumbnail_path == output_dir / "thumb.jpg"
    with Image.open(result.thumbnail_path) as thumbnail:
        assert thumbnail.format == "JPEG"
        assert thumbnail.size == (320, 180)


def test_corrupted_video_raises_invalid_media(tmp_path, output_dir):
    source = tmp_path / "broken.mp4"
    source.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"lixo" * 100)

    with pytest.raises(InvalidMediaError):
        video.process_video(source, output_dir, max_duration_seconds=600)
