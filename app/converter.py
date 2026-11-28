from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from PIL import Image, ImageOps

from app.formats import ImageFormatSpec, SUPPORTED_FORMATS


@dataclass
class ConversionResult:
    source: Path
    output: Path | None
    success: bool
    message: str = ""


def build_output_path(source: Path, spec: ImageFormatSpec) -> Path:
    """Строит путь в той же папке с суффиксом _converted без перезаписи."""
    target_ext = spec.extensions[0]
    candidate = source.with_name(f"{source.stem}_converted{target_ext}")
    counter = 1
    while candidate.exists():
        candidate = source.with_name(f"{source.stem}_converted_{counter}{target_ext}")
        counter += 1
    return candidate


def resize_image(image: Image.Image, scale_percent: int) -> Image.Image:
    """Масштабирует изображение на 100%, 80%, 60% или 40%."""
    if scale_percent >= 100:
        return image
    factor = scale_percent / 100.0
    new_w = max(1, round(image.width * factor))
    new_h = max(1, round(image.height * factor))
    if (new_w, new_h) == image.size:
        return image
    return image.resize((new_w, new_h), Image.Resampling.LANCZOS)


def _flatten_on_white(image: Image.Image) -> Image.Image:
    """Накладывает изображение с альфа-каналом на белый фон."""
    rgba = image.convert("RGBA")
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    composited = Image.alpha_composite(background, rgba)
    return composited.convert("RGB")


def _prepare_for_format(image: Image.Image, spec: ImageFormatSpec) -> Image.Image:
    """Приводит цветовой режим изображения под целевой формат."""
    fmt = spec.pil_format

    if fmt == "JPEG":
        if image.mode in ("RGBA", "LA") or ("transparency" in image.info):
            return _flatten_on_white(image)
        return image.convert("RGB")

    if fmt == "BMP":
        if image.mode in ("RGBA", "LA") or ("transparency" in image.info):
            return _flatten_on_white(image)
        if image.mode not in ("RGB", "L", "P"):
            return image.convert("RGB")
        return image

    if fmt == "ICO":
        rgba = image.convert("RGBA")
        max_side = 256
        if rgba.width > max_side or rgba.height > max_side:
            rgba.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        return rgba

    if fmt == "GIF":
        if image.mode == "RGBA":
            alpha = image.getchannel("A")
            rgb = image.convert("RGB")
            palette_img = rgb.convert("P", palette=Image.Palette.ADAPTIVE, colors=255)
            mask = Image.eval(alpha, lambda a: 255 if a < 128 else 0)
            palette_img.paste(255, mask)
            palette_img.info["transparency"] = 255
            return palette_img
        return image.convert("P", palette=Image.Palette.ADAPTIVE, colors=256)

    if spec.supports_alpha and image.mode in ("RGBA", "LA", "RGB", "L"):
        return image

    return image.convert("RGBA" if spec.supports_alpha else "RGB")


def convert_file(
    source_path: str | Path,
    format_key: str,
    scale_percent: int = 100,
    quality: int | None = None,
) -> ConversionResult:
    """Конвертирует один файл в выбранный формат, масштаб и качество."""
    source = Path(source_path)
    if not source.exists() or not source.is_file():
        return ConversionResult(source, None, False, "Файл не найден")

    spec = SUPPORTED_FORMATS.get(format_key.upper())
    if spec is None:
        return ConversionResult(source, None, False, f"Неподдерживаемый формат: {format_key}")

    if scale_percent not in (100, 80, 60, 40):
        return ConversionResult(source, None, False, f"Недопустимый масштаб: {scale_percent}%")

    if quality is not None and not (1 <= quality <= 100):
        return ConversionResult(source, None, False, f"Недопустимое качество: {quality}")

    try:
        with Image.open(source) as raw_img:
            oriented = ImageOps.exif_transpose(raw_img)
            scaled = resize_image(oriented, scale_percent)
            prepared = _prepare_for_format(scaled, spec)
            output_path = build_output_path(source, spec)

            save_kwargs: dict = {"format": spec.pil_format}
            if spec.pil_format == "ICO":
                save_kwargs["sizes"] = [(prepared.width, prepared.height)]
            elif spec.lossy_quality is not None and spec.pil_format in ("JPEG", "WEBP", "AVIF", "HEIF"):
                effective_quality = quality if quality is not None else spec.lossy_quality
                save_kwargs["quality"] = effective_quality

            prepared.save(output_path, **save_kwargs)
            return ConversionResult(source, output_path, True, "Готово")
    except Exception as exc:
        return ConversionResult(source, None, False, str(exc))
