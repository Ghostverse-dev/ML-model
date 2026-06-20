"""
Image preprocessing helpers aligned with the existing E:\\edit workflow.
"""
from __future__ import annotations

import io

from PIL import Image, ImageOps

from core.config import settings

SUPPORTED_OUTPUT_FORMATS = {"PNG", "JPEG", "WEBP"}


def normalize_output_format(output_format: str | None) -> str:
    normalized = (output_format or "PNG").strip().upper()
    if normalized == "JPG":
        normalized = "JPEG"
    if normalized not in SUPPORTED_OUTPUT_FORMATS:
        allowed = ", ".join(sorted(SUPPORTED_OUTPUT_FORMATS))
        raise ValueError(f"Unsupported output format '{output_format}'. Allowed: {allowed}")
    return normalized


def parse_background_color(
    value: str | tuple[int, int, int] | list[int] | None,
    *,
    default: tuple[int, int, int] | None = None,
) -> tuple[int, int, int]:
    fallback = default or settings.PAD_COLOR

    if value is None:
        return fallback

    if isinstance(value, (tuple, list)):
        if len(value) != 3:
            raise ValueError("Background color must contain exactly 3 values")
        rgb = tuple(int(channel) for channel in value)
    else:
        raw = str(value).strip()
        if not raw:
            return fallback

        if raw.startswith("#"):
            hex_value = raw[1:]
            if len(hex_value) == 3:
                hex_value = "".join(ch * 2 for ch in hex_value)
            if len(hex_value) != 6:
                raise ValueError("Hex background color must be in #RGB or #RRGGBB format")
            try:
                rgb = tuple(int(hex_value[i : i + 2], 16) for i in (0, 2, 4))
            except ValueError as exc:
                raise ValueError("Background color contains invalid hex values") from exc
        else:
            if raw.lower().startswith("rgb(") and raw.endswith(")"):
                raw = raw[4:-1]
            parts = [part.strip() for part in raw.split(",")]
            if len(parts) != 3:
                raise ValueError("Background color must have exactly 3 comma-separated values")
            try:
                rgb = tuple(int(part) for part in parts)
            except ValueError as exc:
                raise ValueError("Background color values must be integers") from exc

    if any(channel < 0 or channel > 255 for channel in rgb):
        raise ValueError("Background color values must be between 0 and 255")

    return rgb


def pad_to_square(
    img: Image.Image,
    background_color: tuple[int, int, int] | None = None,
    *,
    keep_transparency: bool = False,
) -> Image.Image:
    w, h = img.size
    size = max(w, h)

    if keep_transparency and "A" in img.getbands():
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.paste(img, ((size - w) // 2, (size - h) // 2), img)
        return canvas

    canvas_mode = "RGBA" if "A" in img.getbands() else "RGB"
    fill = (background_color or settings.PAD_COLOR) + ((255,) if canvas_mode == "RGBA" else ())
    canvas = Image.new(canvas_mode, (size, size), fill)
    if canvas_mode == "RGBA" and "A" in img.getbands():
        canvas.paste(img, ((size - w) // 2, (size - h) // 2), img)
    else:
        canvas.paste(img, ((size - w) // 2, (size - h) // 2))
    return canvas


def resize_image(img: Image.Image, target_size: int, *, force_square: bool) -> Image.Image:
    if target_size <= 0:
        raise ValueError("target_size must be greater than 0")

    if force_square:
        return img.resize((target_size, target_size), Image.LANCZOS)

    w, h = img.size
    max_side = max(w, h)
    if max_side == target_size:
        return img

    scale = target_size / max_side
    new_size = (
        max(1, int(round(w * scale))),
        max(1, int(round(h * scale))),
    )
    return img.resize(new_size, Image.LANCZOS)


def _remove_background(img: Image.Image) -> Image.Image:
    from rembg import remove

    return remove(img)


def process_image(
    image_bytes: bytes,
    *,
    remove_background: bool = True,
    pad_square: bool = True,
    resize_to: int | None = None,
    background_color: str | tuple[int, int, int] | list[int] | None = None,
    output_format: str = "PNG",
    keep_transparency: bool = False,
) -> bytes:
    resize_target = settings.TARGET_IMAGE_SIZE if resize_to is None else resize_to
    normalized_format = normalize_output_format(output_format)
    rgb_background = parse_background_color(background_color, default=settings.PAD_COLOR)

    if resize_target is not None and resize_target < 0:
        raise ValueError("resize_to must be 0 or greater")
    if keep_transparency and normalized_format != "PNG":
        raise ValueError("Transparency can only be preserved when output_format is PNG")

    img = Image.open(io.BytesIO(image_bytes))
    img = ImageOps.exif_transpose(img).convert("RGBA")

    working = _remove_background(img) if remove_background else img

    if keep_transparency and normalized_format == "PNG":
        if pad_square:
            working = pad_to_square(working, keep_transparency=True)
    else:
        background = Image.new("RGBA", working.size, rgb_background + (255,))
        working = Image.alpha_composite(background, working.convert("RGBA")).convert("RGB")
        if pad_square:
            working = pad_to_square(working, background_color=rgb_background)

    if resize_target:
        working = resize_image(working, resize_target, force_square=pad_square)

    buffer = io.BytesIO()
    save_kwargs = {"quality": 95} if normalized_format == "JPEG" else {}
    working.save(buffer, format=normalized_format, **save_kwargs)
    return buffer.getvalue()
