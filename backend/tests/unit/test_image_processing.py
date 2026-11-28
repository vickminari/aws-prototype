import json
from datetime import datetime
from pathlib import Path

import pytest
from PIL import ExifTags, Image
from PIL.TiffImagePlugin import IFDRational

from app.services.processing import images


def test_png_rgba_returns_properties_and_transparent_webp_thumbnail(tmp_path: Path):
    source = tmp_path / "source.png"
    thumbnail = tmp_path / "thumbnail.webp"
    Image.new("RGBA", (500, 200), (10, 20, 30, 0)).save(source, dpi=(144, 96))

    properties = images.process_image(source, thumbnail)

    assert (properties.width, properties.height) == (500, 200)
    assert properties.color_depth_bits == 32
    assert properties.format == "PNG"
    assert properties.is_animated is False
    assert properties.dpi_x == pytest.approx(144, abs=0.1)
    assert properties.dpi_y == pytest.approx(96, abs=0.1)
    assert thumbnail.is_file()
    with Image.open(thumbnail) as result:
        assert result.format == "WEBP"
        assert result.size == (320, 128)
        assert result.mode == "RGBA"
        assert result.getpixel((0, 0))[3] == 0
        assert not result.getexif()


def test_jpeg_reads_exif_and_converts_gps_to_decimal_degrees(tmp_path: Path):
    source = tmp_path / "source.jpg"
    thumbnail = tmp_path / "thumbnail.webp"
    exif = Image.Exif()
    exif[271] = "Example Camera Co."
    exif[272] = "Model X"
    exif[ExifTags.IFD.Exif] = {
        33434: IFDRational(1, 125),
        33437: IFDRational(28, 10),
        34855: 200,
        36867: "2024:05:06 12:30:45",
    }
    exif[ExifTags.IFD.GPSInfo] = {
        1: "N",
        2: (IFDRational(41), IFDRational(24), IFDRational(12)),
        3: "W",
        4: (IFDRational(71), IFDRational(7), IFDRational(30)),
    }
    Image.new("RGB", (64, 48)).save(source, exif=exif)

    properties = images.process_image(source, thumbnail)

    assert properties.camera_make == "Example Camera Co."
    assert properties.camera_model == "Model X"
    assert properties.color_depth_bits == 24
    assert properties.exposure_time == "1/125"
    assert properties.f_number == pytest.approx(2.8)
    assert properties.iso == 200
    assert properties.taken_at == datetime(2024, 5, 6, 12, 30, 45)
    assert properties.gps_lat == pytest.approx(41.4033333333)
    assert properties.gps_lon == pytest.approx(-71.125)
    json.dumps(properties.exif)
    assert properties.exif["Make"] == "Example Camera Co."


def test_animated_gif_thumbnail_uses_first_frame(tmp_path: Path):
    source = tmp_path / "animated.gif"
    thumbnail = tmp_path / "thumbnail.webp"
    first = Image.new("RGB", (40, 30), "red")
    second = Image.new("RGB", (40, 30), "blue")
    first.save(source, save_all=True, append_images=[second], duration=100, loop=0)

    properties = images.process_image(source, thumbnail)

    assert properties.format == "GIF"
    assert properties.is_animated is True
    with Image.open(thumbnail) as result:
        red, green, blue = result.getpixel((10, 10))[:3]
        assert red > 200
        assert green < 40
        assert blue < 40


def test_exif_orientation_is_applied_to_properties_and_thumbnail(tmp_path: Path):
    source = tmp_path / "rotated.jpg"
    thumbnail = tmp_path / "thumbnail.webp"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (60, 30)).save(source, exif=exif)

    properties = images.process_image(source, thumbnail)

    assert (properties.width, properties.height) == (30, 60)
    with Image.open(thumbnail) as result:
        assert result.size == (30, 60)


def test_webp_is_supported(tmp_path: Path):
    source = tmp_path / "source.webp"
    thumbnail = tmp_path / "thumbnail.webp"
    Image.new("RGB", (40, 30), "green").save(source)

    properties = images.process_image(source, thumbnail)

    assert properties.format == "WEBP"
    assert (properties.width, properties.height) == (40, 30)


def test_image_above_pixel_limit_raises_invalid_media(tmp_path: Path, monkeypatch):
    source = tmp_path / "large.png"
    thumbnail = tmp_path / "thumbnail.webp"
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    Image.new("RGB", (11, 10)).save(source)

    with pytest.raises(images.InvalidMediaError) as error:
        images.process_image(source, thumbnail)

    assert error.value.code == "INVALID_MEDIA"
    assert not thumbnail.exists()


def test_valid_svg_returns_dimensions_and_copies_source_as_thumbnail(tmp_path: Path):
    source = tmp_path / "source.svg"
    thumbnail = tmp_path / "thumbnail.svg"
    content = b'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480"/>'
    source.write_bytes(content)

    properties = images.process_image(source, thumbnail)

    assert (properties.width, properties.height) == (640, 480)
    assert properties.format == "SVG"
    assert properties.color_depth_bits is None
    assert properties.dpi_x is None
    assert properties.dpi_y is None
    assert properties.exif is None
    assert properties.camera_make is None
    assert properties.gps_lat is None
    assert thumbnail.read_bytes() == content


def test_svg_dimensions_can_be_read_from_viewbox(tmp_path: Path):
    source = tmp_path / "viewbox.svg"
    thumbnail = tmp_path / "thumbnail.svg"
    source.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600"/>',
        encoding="utf-8",
    )

    properties = images.process_image(source, thumbnail)

    assert (properties.width, properties.height) == (800, 600)


@pytest.mark.parametrize(
    "entity_declaration",
    ['<!ENTITY xxe SYSTEM "file:///etc/passwd">', '<!ENTITY xxe "local">'],
)
def test_svg_with_entity_declaration_is_rejected(tmp_path: Path, entity_declaration: str):
    source = tmp_path / "unsafe.svg"
    thumbnail = tmp_path / "thumbnail.svg"
    source.write_text(
        f'<!DOCTYPE svg [{entity_declaration}]>'
        '<svg xmlns="http://www.w3.org/2000/svg"/>',
        encoding="utf-8",
    )

    with pytest.raises(images.InvalidMediaError) as error:
        images.process_image(source, thumbnail)

    assert error.value.code == "INVALID_MEDIA"
    assert not thumbnail.exists()


def test_svg_with_non_svg_root_is_rejected(tmp_path: Path):
    source = tmp_path / "invalid.svg"
    thumbnail = tmp_path / "thumbnail.svg"
    source.write_text("<html/>", encoding="utf-8")

    with pytest.raises(images.InvalidMediaError):
        images.process_image(source, thumbnail)

    assert not thumbnail.exists()


def test_non_image_file_raises_invalid_media(tmp_path: Path):
    source = tmp_path / "not-an-image.txt"
    thumbnail = tmp_path / "thumbnail.webp"
    source.write_text("not an image", encoding="utf-8")

    with pytest.raises(images.InvalidMediaError) as error:
        images.process_image(source, thumbnail)

    assert error.value.code == "INVALID_MEDIA"
    assert not thumbnail.exists()
