"""Accepted upload formats and content-based media type detection."""

from dataclasses import dataclass
from xml.sax import SAXException
from xml.sax.handler import ContentHandler

import filetype
from defusedxml.sax import make_parser

from app.core.exceptions import UnsupportedFileError
from app.schemas.file import ACCEPTED_CONTENT_TYPES, media_type_for

EXTENSION_TO_MIME = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "svg": "image/svg+xml",
    "webp": "image/webp",
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "ogg": "audio/ogg",
    "flac": "audio/flac",
    "mp4": "video/mp4",
    "avi": "video/x-msvideo",
    "mov": "video/quicktime",
    "webm": "video/webm",
}

MIME_ALIASES = {
    "audio/x-flac": "audio/flac",
    "audio/x-wav": "audio/wav",
    "image/jpg": "image/jpeg",
}


@dataclass(frozen=True)
class DetectedMedia:
    """Canonical type information confirmed by the file content."""

    media_type: str
    mime_type: str
    extension: str


class _SvgRootHandler(ContentHandler):
    def __init__(self) -> None:
        super().__init__()
        self.root_name: str | None = None

    def startElement(self, name, attrs) -> None:
        if self.root_name is None:
            self.root_name = name.rsplit(":", 1)[-1]


def validate_declared_format(filename: str, declared_content_type: str) -> str:
    """Validate the filename extension and declared MIME type before reserving quota."""
    if "/" in filename or "\\" in filename:
        raise UnsupportedFileError()
    extension = filename.rpartition(".")[2].lower()
    expected_type = EXTENSION_TO_MIME.get(extension)
    if expected_type is None or expected_type != declared_content_type:
        raise UnsupportedFileError()
    if declared_content_type not in ACCEPTED_CONTENT_TYPES:
        raise UnsupportedFileError()
    return extension


def detect_media_type(filename: str, declared_content_type: str, content: bytes) -> DetectedMedia:
    """Detect magic bytes (or an SVG XML root) and match both declared fields."""
    extension = validate_declared_format(filename, declared_content_type)
    if content.startswith((b"\xef\xbb\xbf", b" ", b"\t", b"\r", b"\n")):
        content = content.lstrip(b"\xef\xbb\xbf \t\r\n")

    detected_content_type = "image/svg+xml" if _is_svg(content) else _guess_content_type(content)
    if detected_content_type != declared_content_type:
        raise UnsupportedFileError()

    canonical_extension = "svg" if detected_content_type == "image/svg+xml" else extension
    return DetectedMedia(
        media_type=media_type_for(detected_content_type),
        mime_type=detected_content_type,
        extension=canonical_extension,
    )


def _guess_content_type(content: bytes) -> str | None:
    guessed = filetype.guess(content)
    if guessed is None:
        return None
    mime_type = MIME_ALIASES.get(guessed.mime, guessed.mime)
    return mime_type if mime_type in ACCEPTED_CONTENT_TYPES else None


def _is_svg(content: bytes) -> bool:
    if not content:
        return False
    handler = _SvgRootHandler()
    parser = make_parser()
    parser.setContentHandler(handler)
    try:
        parser.feed(content)
    except (SAXException, ValueError):
        return False
    return handler.root_name == "svg"
