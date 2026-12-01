from __future__ import annotations

from dataclasses import dataclass

from PIL import Image


def _try_register_heif() -> bool:
    try:
        import pillow_heif  # type: ignore

        pillow_heif.register_heif_opener()
        return True
    except Exception:
        return False


def _try_register_avif() -> bool:
    try:
        import pillow_avif  # type: ignore # noqa: F401

        return True
    except Exception:
        return False


HAS_HEIF: bool = _try_register_heif()
# Новые версии Pillow умеют AVIF без отдельного плагина.
HAS_AVIF: bool = _try_register_avif() or ".avif" in Image.registered_extensions()


@dataclass(frozen=True)
class ImageFormatSpec:
    key: str
    label: str
    extensions: tuple[str, ...]
    pil_format: str
    supports_alpha: bool
    lossy_quality: int | None = None


SCALE_OPTIONS: tuple[tuple[str, int], ...] = (
    ("100% — без уменьшения", 100),
    ("80% — лёгкое уменьшение", 80),
    ("60% — среднее уменьшение", 60),
    ("40% — сильное уменьшение", 40),
)

SUPPORTED_FORMATS: dict[str, ImageFormatSpec] = {
    "JPG": ImageFormatSpec(
        key="JPG",
        label="JPG (.jpg)",
        extensions=(".jpg", ".jpeg"),
        pil_format="JPEG",
        supports_alpha=False,
        lossy_quality=92,
    ),
    "PNG": ImageFormatSpec(
        key="PNG",
        label="PNG (.png)",
        extensions=(".png",),
        pil_format="PNG",
        supports_alpha=True,
    ),
    "WEBP": ImageFormatSpec(
        key="WEBP",
        label="WEBP (.webp)",
        extensions=(".webp",),
        pil_format="WEBP",
        supports_alpha=True,
        lossy_quality=90,
    ),
    "BMP": ImageFormatSpec(
        key="BMP",
        label="BMP (.bmp)",
        extensions=(".bmp",),
        pil_format="BMP",
        supports_alpha=False,
    ),
    "TIFF": ImageFormatSpec(
        key="TIFF",
        label="TIFF (.tiff)",
        extensions=(".tif", ".tiff"),
        pil_format="TIFF",
        supports_alpha=True,
    ),
    "GIF": ImageFormatSpec(
        key="GIF",
        label="GIF (.gif)",
        extensions=(".gif",),
        pil_format="GIF",
        supports_alpha=True,
    ),
    "ICO": ImageFormatSpec(
        key="ICO",
        label="ICO (.ico)",
        extensions=(".ico",),
        pil_format="ICO",
        supports_alpha=True,
    ),
    "HEIC": ImageFormatSpec(
        key="HEIC",
        label="HEIC (.heic)",
        extensions=(".heic", ".heif"),
        pil_format="HEIF",
        supports_alpha=True,
        lossy_quality=90,
    ),
    "AVIF": ImageFormatSpec(
        key="AVIF",
        label="AVIF (.avif)",
        extensions=(".avif",),
        pil_format="AVIF",
        supports_alpha=True,
        lossy_quality=85,
    ),
    "TGA": ImageFormatSpec(
        key="TGA",
        label="TGA (.tga)",
        extensions=(".tga",),
        pil_format="TGA",
        supports_alpha=True,
    ),
}

ALL_INPUT_EXTENSIONS: set[str] = {
    ext for spec in SUPPORTED_FORMATS.values() for ext in spec.extensions
}
