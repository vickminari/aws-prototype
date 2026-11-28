"""Image metadata extraction and thumbnail generation (ADR-024, issue #68)."""

import math
import re
import struct
import warnings
from dataclasses import dataclass, replace
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from PIL import ExifTags, Image, ImageOps, UnidentifiedImageError

from app.core.exceptions import InvalidMediaError

MAX_IMAGE_PIXELS = 50_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

_SUPPORTED_FORMATS = {"JPEG", "PNG", "GIF", "WEBP"}
_EXIF_IFD = int(ExifTags.IFD.Exif)
_GPS_IFD = int(ExifTags.IFD.GPSInfo)
_SKIP = object()


@dataclass(frozen=True)
class ImageProperties:
    """Image properties extracted for the `image_metadata` record."""

    width: int | None
    height: int | None
    color_depth_bits: int | None
    dpi_x: float | None
    dpi_y: float | None
    format: str
    is_animated: bool
    exif: dict[str, Any] | None
    camera_make: str | None
    camera_model: str | None
    taken_at: datetime | None
    exposure_time: str | None
    f_number: float | None
    iso: int | None
    gps_lat: float | None
    gps_lon: float | None


def process_image(input_path: str | Path, thumbnail_path: str | Path) -> ImageProperties:
    """Extract image properties and write a WebP thumbnail or an unchanged SVG."""
    source_path = Path(input_path)
    output_path = Path(thumbnail_path)
    if source_path.resolve() == output_path.resolve():
        raise InvalidMediaError("O arquivo original e a miniatura precisam de caminhos distintos")

    if source_path.suffix.lower() == ".svg":
        properties, content = _process_svg(source_path)
        output_path.write_bytes(content)
        return properties

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source_path) as source:
                if source.format not in _SUPPORTED_FORMATS:
                    raise InvalidMediaError("Formato de imagem não suportado")

                image_format = source.format
                is_animated = bool(getattr(source, "is_animated", False))
                source.seek(0)
                dpi_x, dpi_y = _read_dpi(source.info.get("dpi"))
                properties = _read_properties(source, image_format, is_animated, dpi_x, dpi_y)
                source.load()

                image = ImageOps.exif_transpose(source)
                try:
                    image_width, image_height = image.size
                    image.thumbnail((320, 320), Image.Resampling.LANCZOS)
                    if "A" in image.mode or "transparency" in image.info:
                        thumbnail = image.convert("RGBA")
                    else:
                        thumbnail = image.convert("RGB")

                    try:
                        buffer = BytesIO()
                        thumbnail.save(buffer, format="WEBP", exif=b"")
                    finally:
                        thumbnail.close()
                    properties = replace(
                        properties, width=image_width, height=image_height
                    )
                finally:
                    if image is not source:
                        image.close()
    except InvalidMediaError:
        raise
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,
        TypeError,
        ValueError,
        struct.error,
        UnidentifiedImageError,
    ) as exc:
        raise InvalidMediaError() from exc

    output_path.write_bytes(buffer.getvalue())
    return properties


def _read_properties(
    image: Image.Image,
    image_format: str,
    is_animated: bool,
    dpi_x: float | None,
    dpi_y: float | None,
) -> ImageProperties:
    exif = image.getexif()
    exif_ifd = exif.get_ifd(_EXIF_IFD)
    gps_ifd = exif.get_ifd(_GPS_IFD)
    make = _text_value(exif.get(271))
    model = _text_value(exif.get(272))
    taken_at = _capture_datetime(exif_ifd.get(36867) or exif_ifd.get(36868))
    latitude = _gps_coordinate(gps_ifd, 2, 1)
    longitude = _gps_coordinate(gps_ifd, 4, 3)

    return ImageProperties(
        width=image.width,
        height=image.height,
        color_depth_bits=_color_depth(image.mode),
        dpi_x=dpi_x,
        dpi_y=dpi_y,
        format=image_format,
        is_animated=is_animated,
        exif=_json_exif(exif, exif_ifd, gps_ifd),
        camera_make=make,
        camera_model=model,
        taken_at=taken_at,
        exposure_time=_exposure_text(exif_ifd.get(33434)),
        f_number=_float_value(exif_ifd.get(33437)),
        iso=_int_value(exif_ifd.get(34855)),
        gps_lat=latitude,
        gps_lon=longitude,
    )


def _process_svg(source_path: Path) -> tuple[ImageProperties, bytes]:
    try:
        content = source_path.read_bytes()
        root = ElementTree.fromstring(content, forbid_dtd=True)
    except (OSError, DefusedXmlException, ElementTree.ParseError, ValueError) as exc:
        raise InvalidMediaError() from exc

    if root.tag.rsplit("}", 1)[-1] != "svg":
        raise InvalidMediaError("O elemento raiz do SVG deve ser <svg>")

    view_box = _view_box(root.attrib.get("viewBox"))
    width = _svg_dimension(root.attrib.get("width"))
    height = _svg_dimension(root.attrib.get("height"))
    if view_box is not None:
        width = width or view_box[0]
        height = height or view_box[1]

    return (
        ImageProperties(
            width=width,
            height=height,
            color_depth_bits=None,
            dpi_x=None,
            dpi_y=None,
            format="SVG",
            is_animated=False,
            exif=None,
            camera_make=None,
            camera_model=None,
            taken_at=None,
            exposure_time=None,
            f_number=None,
            iso=None,
            gps_lat=None,
            gps_lon=None,
        ),
        content,
    )


def _read_dpi(value: Any) -> tuple[float | None, float | None]:
    if not isinstance(value, (tuple, list)) or len(value) < 2:
        return None, None
    return _float_value(value[0]), _float_value(value[1])


def _color_depth(mode: str) -> int | None:
    if mode == "1":
        return 1
    if mode in {"L", "P"}:
        return 8
    if mode.startswith("I;16"):
        return 16
    return {
        "LA": 16,
        "RGB": 24,
        "YCbCr": 24,
        "HSV": 24,
        "RGBA": 32,
        "RGBX": 32,
        "CMYK": 32,
        "I": 32,
        "F": 32,
    }.get(mode)


def _capture_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip(), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def _exposure_text(value: Any) -> str | None:
    if value is None:
        return None
    numerator = getattr(value, "numerator", None)
    denominator = getattr(value, "denominator", None)
    if numerator is not None and denominator is not None:
        return str(numerator) if denominator == 1 else f"{numerator}/{denominator}"
    return str(value)


def _gps_coordinate(gps: dict[int, Any], coordinate_tag: int, reference_tag: int) -> float | None:
    values = gps.get(coordinate_tag)
    reference = gps.get(reference_tag)
    if not isinstance(values, (tuple, list)) or len(values) != 3:
        return None
    try:
        degrees, minutes, seconds = (float(value) for value in values)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    coordinate = degrees + minutes / 60 + seconds / 3600
    if _text_value(reference) in {"S", "W"}:
        coordinate = -coordinate
    return coordinate


def _json_exif(
    exif: Image.Exif, exif_ifd: dict[int, Any], gps_ifd: dict[int, Any]
) -> dict[str, Any] | None:
    values = _named_values(
        {tag: value for tag, value in exif.items() if tag not in {_EXIF_IFD, _GPS_IFD}},
        ExifTags.TAGS,
    )
    nested_exif = _named_values(exif_ifd, ExifTags.TAGS)
    nested_gps = _named_values(gps_ifd, ExifTags.GPSTAGS)
    if nested_exif:
        values["Exif"] = nested_exif
    if nested_gps:
        values["GPSInfo"] = nested_gps
    return values or None


def _named_values(values: dict[int, Any], names: dict[int, str]) -> dict[str, Any]:
    result = {}
    for tag, value in values.items():
        serialized = _json_value(value)
        if serialized is not _SKIP:
            result[names.get(tag, str(tag))] = serialized
    return result


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else _SKIP
    if isinstance(value, (tuple, list)):
        items = [_json_value(item) for item in value]
        return [item for item in items if item is not _SKIP]
    return _SKIP


def _float_value(value: Any) -> float | None:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return result if math.isfinite(result) else None


def _int_value(value: Any) -> int | None:
    number = _float_value(value)
    return int(number) if number is not None else None


def _text_value(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _svg_dimension(value: str | None) -> int | None:
    if value is None:
        return None
    match = re.fullmatch(r"\s*([+]?(?:\d+(?:\.\d*)?|\.\d+))(?:px)?\s*", value)
    if not match:
        return None
    dimension = float(match.group(1))
    return round(dimension) if math.isfinite(dimension) and dimension > 0 else None


def _view_box(value: str | None) -> tuple[int, int] | None:
    if value is None:
        return None
    try:
        parts = [float(part) for part in re.split(r"[\s,]+", value.strip())]
    except ValueError:
        return None
    if len(parts) != 4 or not all(math.isfinite(part) for part in parts):
        return None
    width, height = parts[2], parts[3]
    if width <= 0 or height <= 0:
        return None
    return round(width), round(height)
