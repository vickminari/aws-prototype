import pytest

from app.core.exceptions import UnsupportedFileError
from app.services.media_types import detect_media_type

FORMATS = [
    ("photo.jpg", "image/jpeg", b"\xff\xd8\xff\xe0" + b"\x00" * 64),
    ("photo.png", "image/png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64),
    ("photo.gif", "image/gif", b"GIF89a" + b"\x00" * 64),
    ("photo.svg", "image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"/>'),
    (
        "photo.webp",
        "image/webp",
        b"RIFF" + b"\x00\x00\x00\x00" + b"WEBPVP8 " + b"\x00" * 64,
    ),
    ("audio.mp3", "audio/mpeg", b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 64),
    (
        "audio.wav",
        "audio/wav",
        b"RIFF" + b"\x00\x00\x00\x00" + b"WAVEfmt " + b"\x00" * 64,
    ),
    ("audio.ogg", "audio/ogg", b"OggS" + b"\x00" * 64),
    ("audio.flac", "audio/flac", b"fLaC" + b"\x00" * 64),
    ("video.mp4", "video/mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64),
    ("video.avi", "video/x-msvideo", b"RIFF" + b"\x00\x00\x00\x00" + b"AVI " + b"\x00" * 64),
    ("video.mov", "video/quicktime", b"\x00\x00\x00\x18ftypqt  " + b"\x00" * 64),
    (
        "video.webm",
        "video/webm",
        bytes.fromhex("1a45dfa39f4286810142f7810142f2810442f381084282847765626d"),
    ),
]


@pytest.mark.parametrize(("filename", "content_type", "content"), FORMATS)
def test_detects_each_accepted_format(filename, content_type, content):
    detected = detect_media_type(filename, content_type, content)

    assert detected.mime_type == content_type
    assert detected.extension == filename.rpartition(".")[2]


@pytest.mark.parametrize(
    ("filename", "content_type", "content"),
    [
        ("photo.jpg", "image/jpeg", b"plain text"),
        ("photo.png", "image/png", b'<svg xmlns="http://www.w3.org/2000/svg"/>'),
        ("photo.svg", "image/svg+xml", b"<html/>"),
        (
            "photo.svg",
            "image/svg+xml",
            b'<!DOCTYPE svg [<!ENTITY x "x">]><svg>&x;</svg>',
        ),
        ("photo.jpg", "image/png", b"\x89PNG\r\n\x1a\n"),
    ],
)
def test_rejects_mismatched_extension_type_or_content(filename, content_type, content):
    with pytest.raises(UnsupportedFileError):
        detect_media_type(filename, content_type, content)
