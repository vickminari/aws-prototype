"""Regras de versões do vídeo (ADR-023) com o ffprobe/ffmpeg simulados: rodam sem FFmpeg."""

import subprocess
import sys
from pathlib import Path

import pytest

from app.core.exceptions import InvalidMediaError, VideoTooLongError
from app.services.processing import video

MP4 = "mov,mp4,m4a,3gp,3g2,mj2"


def _probe(
    width: int,
    height: int,
    *,
    format_name: str = MP4,
    video_codec: str = "h264",
    pix_fmt: str = "yuv420p",
    audio_codec: str | None = "aac",
    duration: str | None = "5.000000",
    frame_rate: str = "30/1",
    bit_rate: str | None = "2000000",
    rotation: int | None = None,
) -> dict:
    video_stream = {
        "index": 0,
        "codec_type": "video",
        "codec_name": video_codec,
        "width": width,
        "height": height,
        "pix_fmt": pix_fmt,
        "avg_frame_rate": frame_rate,
        "disposition": {"attached_pic": 0},
    }
    if rotation is not None:
        video_stream["side_data_list"] = [
            {"side_data_type": "Display Matrix", "rotation": rotation}
        ]
    streams = [video_stream]
    if audio_codec is not None:
        streams.append({"index": 1, "codec_type": "audio", "codec_name": audio_codec})
    fmt = {"format_name": format_name}
    if duration is not None:
        fmt["duration"] = duration
    if bit_rate is not None:
        fmt["bit_rate"] = bit_rate
    return {"format": fmt, "streams": streams}


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "original.bin"
    path.write_bytes(b"0" * 1234)
    return path


@pytest.fixture
def output_dir(tmp_path: Path) -> Path:
    path = tmp_path / "out"
    path.mkdir()
    return path


@pytest.fixture
def fake_ffmpeg(monkeypatch, output_dir: Path):
    """Simula `ffmpeg.probe` com o JSON dado e `ffmpeg.run` criando os arquivos de saída."""

    def install(probe_data: dict) -> list[list[str]]:
        calls: list[list[str]] = []
        monkeypatch.setattr(video.ffmpeg, "probe", lambda path: probe_data)

        def run(args, **kwargs):
            calls.append(list(args))
            for arg in args:
                if Path(arg).parent == output_dir:
                    Path(arg).write_bytes(b"x" * 10)

        monkeypatch.setattr(video.ffmpeg, "run", run)
        return calls

    return install


def _labels(result) -> list[str]:
    return [variant.label for variant in result.variants]


def test_original_above_1080p_is_download_only_and_gets_three_versions(
    fake_ffmpeg, source, output_dir
):
    calls = fake_ffmpeg(_probe(3840, 2160))

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert _labels(result) == ["1080p", "720p", "480p"]
    assert not any(variant.is_original for variant in result.variants)
    assert [(v.width, v.height) for v in result.variants] == [(1920, 1080), (1280, 720), (854, 480)]
    assert result.default_variant == "1080p"
    assert all(variant.path.parent == output_dir for variant in result.variants)
    assert result.variants[0].path.name == "1080p.mp4"
    transcode = [call for call in calls if any(arg.endswith(".mp4") for arg in call)]
    assert len(transcode) == 1
    assert "split=3" in transcode[0][transcode[0].index("-filter_complex") + 1]


def test_compatible_original_up_to_1080p_is_the_top_version_without_copy(
    fake_ffmpeg, source, output_dir
):
    fake_ffmpeg(_probe(1920, 1080))

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    top = result.variants[0]
    assert (top.label, top.width, top.height) == ("1080p", 1920, 1080)
    assert top.is_original is True
    assert top.path == source
    assert top.size_bytes == 1234
    assert not (output_dir / "1080p.mp4").exists()
    assert _labels(result) == ["1080p", "720p", "480p"]


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"video_codec": "hevc"}, "HEVC não toca em todos os navegadores"),
        ({"pix_fmt": "yuv422p"}, "só yuv420p é seguro"),
        ({"audio_codec": "pcm_s16le"}, "áudio PCM não é aceito no MP4 do navegador"),
        ({"format_name": "avi", "video_codec": "mpeg4"}, "AVI não toca no navegador"),
    ],
)
def test_incompatible_original_is_transcoded_at_native_resolution(
    fake_ffmpeg, source, output_dir, changes, reason
):
    fake_ffmpeg(_probe(1280, 720, **changes))

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert _labels(result) == ["720p", "480p"], reason
    top = result.variants[0]
    assert top.is_original is False
    assert top.path == output_dir / "720p.mp4"
    assert (top.width, top.height) == (1280, 720)
    assert top.size_bytes == 10


@pytest.mark.parametrize(
    ("format_name", "video_codec", "audio_codec"),
    [
        ("matroska,webm", "vp9", "opus"),
        ("matroska,webm", "vp8", "vorbis"),
        (MP4, "av1", "mp3"),
        (MP4, "h264", None),
    ],
)
def test_browser_compatible_combinations_keep_the_original(
    fake_ffmpeg, source, output_dir, format_name, video_codec, audio_codec
):
    fake_ffmpeg(
        _probe(854, 480, format_name=format_name, video_codec=video_codec, audio_codec=audio_codec)
    )

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert _labels(result) == ["480p"]
    assert result.variants[0].is_original is True


def test_rotated_phone_video_uses_displayed_dimensions(fake_ffmpeg, source, output_dir):
    fake_ffmpeg(_probe(1920, 1080, rotation=-90))

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert (result.properties.width, result.properties.height) == (1080, 1920)
    assert [(v.width, v.height) for v in result.variants] == [(1080, 1920), (720, 1280), (480, 854)]


def test_odd_native_resolution_is_transcoded_to_even_dimensions(fake_ffmpeg, source, output_dir):
    fake_ffmpeg(_probe(853, 479, format_name="avi", video_codec="mpeg4"))

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert _labels(result) == ["479p"]
    assert (result.variants[0].width, result.variants[0].height) == (852, 478)


def test_properties_parse_rates_codecs_and_container(fake_ffmpeg, source, output_dir):
    fake_ffmpeg(_probe(1280, 720, frame_rate="30000/1001", duration="12.5", bit_rate="845000"))

    properties = video.process_video(source, output_dir, max_duration_seconds=600).properties

    assert properties.duration_seconds == pytest.approx(12.5)
    assert properties.fps == pytest.approx(29.97, abs=0.01)
    assert properties.bitrate == 845000
    assert properties.video_codec == "h264"
    assert properties.audio_codec == "aac"
    assert properties.container == MP4


def test_unknown_frame_rate_and_bitrate_become_none(fake_ffmpeg, source, output_dir):
    fake_ffmpeg(_probe(640, 360, frame_rate="0/0", bit_rate=None))

    properties = video.process_video(source, output_dir, max_duration_seconds=600).properties

    assert properties.fps is None
    assert properties.bitrate is None


def test_duration_above_limit_raises_video_too_long_before_encoding(
    fake_ffmpeg, source, output_dir
):
    calls = fake_ffmpeg(_probe(1920, 1080, duration="600.5"))

    with pytest.raises(VideoTooLongError) as exc_info:
        video.process_video(source, output_dir, max_duration_seconds=600)

    assert exc_info.value.code == "VIDEO_TOO_LONG"
    assert calls == []


def test_duration_equal_to_limit_is_accepted(fake_ffmpeg, source, output_dir):
    fake_ffmpeg(_probe(640, 360, duration="600.0"))

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert result.properties.duration_seconds == pytest.approx(600)


def test_file_without_video_stream_is_invalid_media(fake_ffmpeg, source, output_dir):
    data = _probe(640, 360)
    data["streams"] = [stream for stream in data["streams"] if stream["codec_type"] != "video"]
    fake_ffmpeg(data)

    with pytest.raises(InvalidMediaError):
        video.process_video(source, output_dir, max_duration_seconds=600)


def test_cover_art_stream_is_not_taken_as_the_video(fake_ffmpeg, source, output_dir):
    data = _probe(1280, 720)
    cover = {
        "index": 2,
        "codec_type": "video",
        "codec_name": "mjpeg",
        "width": 600,
        "height": 600,
        "disposition": {"attached_pic": 1},
    }
    data["streams"].insert(0, cover)
    fake_ffmpeg(data)

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert result.properties.video_codec == "h264"
    assert (result.properties.width, result.properties.height) == (1280, 720)


def test_file_without_known_duration_is_invalid_media(fake_ffmpeg, source, output_dir):
    fake_ffmpeg(_probe(640, 360, duration=None))

    with pytest.raises(InvalidMediaError):
        video.process_video(source, output_dir, max_duration_seconds=600)


def test_thumbnail_is_written_to_output_dir(fake_ffmpeg, source, output_dir):
    calls = fake_ffmpeg(_probe(640, 360))

    result = video.process_video(source, output_dir, max_duration_seconds=600)

    assert result.thumbnail_path == output_dir / "thumb.jpg"
    thumbnail_call = next(call for call in calls if call[-1] == str(result.thumbnail_path))
    assert thumbnail_call[thumbnail_call.index("-frames:v") + 1] == "1"


def test_output_dir_must_not_contain_the_original_output_names(fake_ffmpeg, output_dir):
    fake_ffmpeg(_probe(640, 360))
    source = output_dir / "thumb.jpg"
    source.write_bytes(b"0")

    with pytest.raises(InvalidMediaError):
        video.process_video(source, output_dir, max_duration_seconds=600)


def test_video_module_does_not_import_fastapi_boto3_or_sqlalchemy():
    code = (
        "import sys, app.services.processing.video; "
        "print([m for m in ('fastapi', 'boto3', 'sqlalchemy') if m in sys.modules])"
    )
    output = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
        cwd=Path(__file__).resolve().parents[2],
    ).stdout

    assert output.strip() == "[]"
