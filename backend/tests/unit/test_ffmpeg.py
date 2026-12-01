import json
import subprocess
from pathlib import Path

import pytest

from app.core.exceptions import InvalidMediaError, MediaProcessingError
from app.services.processing import ffmpeg


class _FakeRun:
    """Substitui `subprocess.run` e guarda os argumentos de cada chamada."""

    def __init__(self, *, returncode=0, stdout=b"", stderr=b"", error=None):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.error = error
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, self.stderr)


@pytest.fixture
def fake_run(monkeypatch):
    def install(**kwargs):
        fake = _FakeRun(**kwargs)
        monkeypatch.setattr(ffmpeg.subprocess, "run", fake)
        return fake

    return install


def test_probe_returns_ffprobe_json_using_argument_list_and_timeout(fake_run, tmp_path: Path):
    data = {"format": {"format_name": "avi"}, "streams": []}
    fake = fake_run(stdout=json.dumps(data).encode())
    source = tmp_path / "video.avi"

    result = ffmpeg.probe(source)

    assert result == data
    cmd, kwargs = fake.calls[0]
    assert isinstance(cmd, list)
    assert cmd[0] == "ffprobe"
    assert {"-show_format", "-show_streams"} <= set(cmd)
    assert cmd[cmd.index("-print_format") + 1] == "json"
    assert cmd[-1] == f"file:{source.resolve()}"
    assert kwargs["timeout"] == ffmpeg.FFPROBE_TIMEOUT_SECONDS == 30
    assert kwargs.get("shell") in (None, False)


def test_probe_and_run_only_read_local_files_of_the_accepted_formats(fake_run, tmp_path: Path):
    fake = fake_run(stdout=b"{}")

    ffmpeg.probe(tmp_path / "a.mp4")
    ffmpeg.run([*ffmpeg.input_args(tmp_path / "a.mp4"), str(tmp_path / "out.mp4")])

    for cmd, _ in fake.calls:
        assert cmd[cmd.index("-protocol_whitelist") + 1] == "file"
        formats = cmd[cmd.index("-format_whitelist") + 1].split(",")
        assert {"mov", "mp4", "avi", "webm", "matroska"} <= set(formats)
        assert "hls" not in formats
        assert "concat" not in formats


def test_probe_with_nonzero_exit_raises_invalid_media(fake_run, tmp_path: Path):
    fake_run(returncode=1, stderr=b"moov atom not found")

    with pytest.raises(InvalidMediaError):
        ffmpeg.probe(tmp_path / "broken.mp4")


def test_probe_with_unreadable_json_raises_invalid_media(fake_run, tmp_path: Path):
    fake_run(stdout=b"not json")

    with pytest.raises(InvalidMediaError):
        ffmpeg.probe(tmp_path / "video.mp4")


def test_probe_timeout_raises_processing_error(fake_run, tmp_path: Path):
    fake_run(error=subprocess.TimeoutExpired(["ffprobe"], 30))

    with pytest.raises(MediaProcessingError):
        ffmpeg.probe(tmp_path / "video.mp4")


def test_probe_without_ffprobe_installed_raises_processing_error(fake_run, tmp_path: Path):
    fake_run(error=FileNotFoundError("ffprobe"))

    with pytest.raises(MediaProcessingError):
        ffmpeg.probe(tmp_path / "video.mp4")


def test_run_calls_ffmpeg_without_stdin_and_with_transcode_timeout(fake_run, tmp_path: Path):
    fake = fake_run()

    ffmpeg.run(["-i", "file:in.mp4", str(tmp_path / "out.mp4")])

    cmd, kwargs = fake.calls[0]
    assert cmd[0] == "ffmpeg"
    assert "-nostdin" in cmd
    assert "-y" in cmd
    assert cmd[-1] == str(tmp_path / "out.mp4")
    assert kwargs["timeout"] == ffmpeg.FFMPEG_TIMEOUT_SECONDS == 900
    assert kwargs.get("shell") in (None, False)


def test_run_with_nonzero_exit_raises_processing_error(fake_run):
    fake_run(returncode=1, stderr=b"Conversion failed!")

    with pytest.raises(MediaProcessingError):
        ffmpeg.run(["-i", "file:in.mp4", "out.mp4"])


def test_run_timeout_raises_processing_error(fake_run):
    fake_run(error=subprocess.TimeoutExpired(["ffmpeg"], 900))

    with pytest.raises(MediaProcessingError):
        ffmpeg.run(["-i", "file:in.mp4", "out.mp4"])


def test_run_without_ffmpeg_installed_raises_processing_error(fake_run):
    fake_run(error=FileNotFoundError("ffmpeg"))

    with pytest.raises(MediaProcessingError):
        ffmpeg.run(["-i", "file:in.mp4", "out.mp4"])


def test_is_available_requires_ffmpeg_and_ffprobe(monkeypatch):
    found = {"ffmpeg": "/usr/bin/ffmpeg", "ffprobe": None}
    monkeypatch.setattr(ffmpeg.shutil, "which", found.get)
    assert ffmpeg.is_available() is False

    found["ffprobe"] = "/usr/bin/ffprobe"
    assert ffmpeg.is_available() is True
