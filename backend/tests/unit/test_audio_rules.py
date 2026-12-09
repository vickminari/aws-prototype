"""Regras do processamento de áudio com o ffprobe/ffmpeg simulados: rodam sem FFmpeg."""

import subprocess
import sys
from pathlib import Path

import pytest

from app.core.exceptions import InvalidMediaError, MediaProcessingError
from app.services.processing import audio


def _probe(
    *,
    codec: str = "mp3",
    format_name: str = "mp3",
    sample_rate: str | None = "44100",
    channels: int | None = 2,
    duration: str | None = "3.500000",
    stream_duration: str | None = None,
    bit_rate: str | None = "128000",
    stream_bit_rate: str | None = None,
    cover_index: int | None = None,
) -> dict:
    audio_stream: dict = {"index": 0, "codec_type": "audio", "codec_name": codec}
    if sample_rate is not None:
        audio_stream["sample_rate"] = sample_rate
    if channels is not None:
        audio_stream["channels"] = channels
    if stream_duration is not None:
        audio_stream["duration"] = stream_duration
    if stream_bit_rate is not None:
        audio_stream["bit_rate"] = stream_bit_rate
    streams = [audio_stream]
    if cover_index is not None:
        streams.append(
            {
                "index": cover_index,
                "codec_type": "video",
                "codec_name": "mjpeg",
                "width": 600,
                "height": 600,
                "disposition": {"attached_pic": 1},
            }
        )
    fmt: dict = {"format_name": format_name}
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
    """Simula `ffmpeg.probe` com o JSON dado e `ffmpeg.run` criando os arquivos de saída.

    Com `fail=True`, `ffmpeg.run` deixa um arquivo parcial e lança `MediaProcessingError`.
    """

    def install(probe_data: dict, *, fail: bool = False) -> list[list[str]]:
        calls: list[list[str]] = []
        monkeypatch.setattr(audio.ffmpeg, "probe", lambda path: probe_data)

        def run(args, **kwargs):
            calls.append(list(args))
            for arg in args:
                if Path(arg).parent == output_dir:
                    Path(arg).write_bytes(b"x" * 10)
            if fail:
                raise MediaProcessingError()

        monkeypatch.setattr(audio.ffmpeg, "run", run)
        return calls

    return install


def test_properties_parse_duration_bitrate_sample_rate_channels_and_codec(
    fake_ffmpeg, source, output_dir
):
    fake_ffmpeg(_probe())

    properties = audio.process_audio(source, output_dir).properties

    assert properties == audio.AudioProperties(
        duration_seconds=3.5, bitrate=128000, sample_rate=44100, channels=2, codec="mp3"
    )


def test_duration_and_bitrate_fall_back_to_the_audio_stream(fake_ffmpeg, source, output_dir):
    fake_ffmpeg(
        _probe(duration=None, stream_duration="2.25", bit_rate=None, stream_bit_rate="96000")
    )

    properties = audio.process_audio(source, output_dir).properties

    assert properties.duration_seconds == 2.25
    assert properties.bitrate == 96000


def test_unknown_sample_rate_channels_and_bitrate_become_none(fake_ffmpeg, source, output_dir):
    fake_ffmpeg(_probe(sample_rate="0", channels=None, bit_rate="N/A"))

    properties = audio.process_audio(source, output_dir).properties

    assert properties.sample_rate is None
    assert properties.channels is None
    assert properties.bitrate is None


def test_original_is_not_transcoded_and_nothing_is_generated_without_cover(
    fake_ffmpeg, source, output_dir
):
    calls = fake_ffmpeg(_probe())

    result = audio.process_audio(source, output_dir)

    assert result.thumbnail_path is None
    assert calls == []
    assert list(output_dir.iterdir()) == []
    assert source.read_bytes() == b"0" * 1234


def test_file_without_audio_stream_is_invalid_media(fake_ffmpeg, source, output_dir):
    data = _probe()
    data["streams"] = []
    fake_ffmpeg(data)

    with pytest.raises(InvalidMediaError):
        audio.process_audio(source, output_dir)


def test_file_without_known_duration_is_invalid_media(fake_ffmpeg, source, output_dir):
    fake_ffmpeg(_probe(duration=None))

    with pytest.raises(InvalidMediaError):
        audio.process_audio(source, output_dir)


def test_embedded_cover_becomes_thumbnail_from_its_own_stream(fake_ffmpeg, source, output_dir):
    calls = fake_ffmpeg(_probe(cover_index=1))

    result = audio.process_audio(source, output_dir)

    assert result.thumbnail_path == output_dir / "thumb.jpg"
    assert len(calls) == 1
    call = calls[0]
    assert call[-1] == str(output_dir / "thumb.jpg")
    assert call[call.index("-map") + 1] == "0:1"
    assert call[call.index("-frames:v") + 1] == "1"
    assert result.properties.codec == "mp3"


def test_cover_extraction_failure_keeps_the_audio_without_thumbnail(
    fake_ffmpeg, source, output_dir
):
    fake_ffmpeg(_probe(cover_index=1), fail=True)

    result = audio.process_audio(source, output_dir)

    assert result.thumbnail_path is None
    assert result.properties.duration_seconds == 3.5
    assert list(output_dir.iterdir()) == []


def test_output_dir_is_created_when_there_is_a_cover(fake_ffmpeg, source, tmp_path):
    fake_ffmpeg(_probe(cover_index=1))
    output_dir = tmp_path / "novo"

    audio.process_audio(source, output_dir)

    assert output_dir.is_dir()


def test_original_cannot_be_the_thumbnail_path(fake_ffmpeg, output_dir):
    fake_ffmpeg(_probe(cover_index=1))
    source = output_dir / "thumb.jpg"
    source.write_bytes(b"0")

    with pytest.raises(InvalidMediaError):
        audio.process_audio(source, output_dir)


def test_audio_module_does_not_import_fastapi_boto3_or_sqlalchemy():
    code = (
        "import sys, app.services.processing.audio; "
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
