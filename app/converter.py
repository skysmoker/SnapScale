from __future__ import annotations

import errno
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from app.formats import ImageFormatSpec, SUPPORTED_FORMATS
from app.logger import logger

VALID_SCALES = (100, 80, 60, 40)


def friendly_error(exc: Exception) -> str:
    """Переводит типовые ошибки Pillow и файловой системы в понятный текст."""
    if isinstance(exc, PermissionError):
        return "Нет доступа к файлу или папке"
    if isinstance(exc, FileNotFoundError):
        return "Файл не найден"
    if isinstance(exc, UnidentifiedImageError):
        return "Файл не является изображением или повреждён"
    if isinstance(exc, OSError):
        if getattr(exc, "errno", None) == errno.ENOSPC:
            return "Недостаточно места на диске"
        if getattr(exc, "errno", None) in (errno.EACCES, errno.EPERM):
            return "Нет прав на запись в папку"
    return str(exc)


@dataclass
class ConversionResult:
    source: Path
    output: Path | None
    success: bool
    message: str


def build_output_path(
    source: Path,
    spec: ImageFormatSpec,
    output_dir: Path | None = None,
) -> Path:
    target_dir = output_dir if output_dir is not None else source.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    ext = spec.extensions[0]
    base_name = f"{source.stem}_converted"
    candidate = target_dir / f"{base_name}{ext}"
    counter = 1
    while candidate.exists():
        candidate = target_dir / f"{base_name}_{counter}{ext}"
        counter += 1
    return candidate


def resize_image(image: Image.Image, scale_percent: int) -> Image.Image:
    if scale_percent not in VALID_SCALES:
        raise ValueError(f"Unsupported scale percent: {scale_percent}")
    if scale_percent == 100:
        return image.copy()
    width, height = image.size
    new_w = max(1, round(width * scale_percent / 100))
    new_h = max(1, round(height * scale_percent / 100))
    return image.resize((new_w, new_h), Image.Resampling.LANCZOS)


def _flatten_on_white(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    composited = Image.alpha_composite(background, rgba)
    return composited.convert("RGB")


def _prepare_for_format(image: Image.Image, spec: ImageFormatSpec) -> Image.Image:
    has_alpha = image.mode in ("RGBA", "LA") or (
        image.mode == "P" and "transparency" in image.info
    )
    if not spec.supports_alpha and has_alpha:
        return _flatten_on_white(image)

    if spec.pil_format == "JPEG":
        return image.convert("RGB")
    if not spec.supports_alpha and image.mode not in ("RGB", "L"):
        return image.convert("RGB")
    return image.copy()


def _build_save_kwargs(
    spec: ImageFormatSpec,
    quality: int | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if spec.pil_format:
        kwargs["format"] = spec.pil_format
    if spec.lossy_quality is not None:
        effective_quality = quality if quality is not None else spec.lossy_quality
        kwargs["quality"] = effective_quality
    if spec.pil_format == "JPEG":
        kwargs["optimize"] = True
    elif spec.pil_format == "PNG":
        kwargs["optimize"] = True
    return kwargs


def convert_file(
    source: Path,
    format_key: str,
    scale_percent: int = 100,
    quality: int | None = None,
    output_dir: Path | None = None,
) -> ConversionResult:
    if not source.exists() or not source.is_file():
        return ConversionResult(source, None, False, "Файл не найден")

    spec = SUPPORTED_FORMATS.get(format_key)
    if spec is None:
        return ConversionResult(source, None, False, f"Неподдерживаемый формат: {format_key}")

    if scale_percent not in VALID_SCALES:
        return ConversionResult(source, None, False, f"Недопустимый масштаб: {scale_percent}%")

    if quality is not None and not (1 <= quality <= 100):
        return ConversionResult(source, None, False, f"Недопустимое качество: {quality}")

    try:
        with Image.open(source) as raw_img:
            oriented = ImageOps.exif_transpose(raw_img)
            scaled = resize_image(oriented, scale_percent)
            prepared = _prepare_for_format(scaled, spec)
            output_path = build_output_path(source, spec, output_dir=output_dir)
            save_kwargs = _build_save_kwargs(spec, quality=quality)
            prepared.save(output_path, **save_kwargs)
            return ConversionResult(source, output_path, True, "Готово")
    except Exception as exc:
        logger.error("Failed to convert %s to %s: %s", source, format_key, exc)
        return ConversionResult(source, None, False, friendly_error(exc))
