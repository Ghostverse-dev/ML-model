from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import mimetypes
import os
import re
import time
import httpx
import asyncio
from typing import Any
from PIL import Image

from core.config import settings

from utils.image import normalize_output_format as normalize_processed_output_format
from utils.image import process_image
from utils.image_utils import resolve_aspect_ratio
from utils.text_utils import clean_unregistered_anchors
from core.http_client import get_http_client

# Configuration is now handled centrally via core.config.settings (DB + Env fallback)

from core.db import (
    render_prompt, PromptKeys
)

logger = logging.getLogger("storybook_api.images")

SUPPORTED_IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
}
MAX_REFERENCE_IMAGES = 10
DEFAULT_REQUEST_CONNECT_TIMEOUT_SECONDS = 30
DEFAULT_REQUEST_READ_TIMEOUT_SECONDS = 300
DEFAULT_STATUS_READ_TIMEOUT_SECONDS = 120
DEFAULT_DOWNLOAD_TIMEOUT_SECONDS = 180
DEFAULT_SUBMIT_RETRIES = 2
DEFAULT_REFERENCE_MAX_DIMENSION = 1024
DEFAULT_REFERENCE_JPEG_QUALITY = 75
SUPPORTED_PREPROCESS_OUTPUT_FORMATS = {
    "jpeg": ".jpg",
    "jpg": ".jpg",
    "png": ".png",
    "webp": ".webp",
}

BRACKETED_CHAR_PATTERN = re.compile(r"@([A-Za-z][A-Za-z0-9 _-]*?)\[([^\]]*)\]")
BARE_CHAR_PATTERN = re.compile(r"@([A-Za-z][A-Za-z0-9_-]*)")


def normalize_character_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def parse_character_tags(prompt: str) -> list[dict[str, str]]:
    """Return ordered unique characters from @Name and @Name[description] tags."""
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    occupied: list[tuple[int, int]] = []

    def add_match(raw_name: str, raw_desc: str) -> None:
        norm_name = normalize_character_name(raw_name)
        if not norm_name or norm_name in seen:
            return
        seen.add(norm_name)
        description = " ".join((raw_desc or "").strip().split())
        result.append(
            {
                "name": norm_name,
                "display_name": " ".join(raw_name.strip().split()),
                "description": description,
            }
        )

    for match in BRACKETED_CHAR_PATTERN.finditer(prompt):
        occupied.append((match.start(), match.end()))
        add_match(match.group(1), match.group(2))

    def overlaps(start: int, end: int) -> bool:
        return any(not (end <= left or start >= right) for left, right in occupied)

    for match in BARE_CHAR_PATTERN.finditer(prompt):
        if overlaps(match.start(), match.end()):
            continue
        add_match(match.group(1), "")

    return result


def extract_all_story_characters(pages: list[Any]) -> list[dict[str, str]]:
    char_map: dict[str, dict[str, str]] = {}
    for page in pages:
        prompt = getattr(page, "prompt", None)
        if prompt is None and isinstance(page, dict):
            prompt = page.get("prompt", "")
        for char in parse_character_tags(prompt or ""):
            char_map.setdefault(char["name"], char)
    return list(char_map.values())


def replace_tag_with_name(prompt: str) -> str:
    cleaned = BRACKETED_CHAR_PATTERN.sub(lambda match: " ".join(match.group(1).split()), prompt)
    cleaned = BARE_CHAR_PATTERN.sub(lambda match: " ".join(match.group(1).split()), cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def slugify_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", normalize_character_name(name))


def _extract_character_sequence_index(basename: str, target_slug: str) -> int | None:
    file_slug = slugify_name(basename)
    if file_slug == target_slug:
        return 1

    match = re.fullmatch(rf"{re.escape(target_slug)}(\d+)", file_slug)
    if match:
        return int(match.group(1))

    return None


def _character_image_sort_key(path: str, target_slug: str) -> tuple[int, str]:
    basename = os.path.splitext(os.path.basename(path))[0]
    sequence = _extract_character_sequence_index(basename, target_slug)
    if sequence is None:
        sequence = 10_000
    return sequence, os.path.basename(path).lower()


# list_images_for_character_flat_refs is being removed in favor of in-memory S3 key mapping.


async def build_character_reference_map(pages: list[Any], character_keys_map: dict[str, list[str]]) -> dict[str, list[str]]:
    """Asynchronously build reference map using pre-fetched S3 keys."""
    characters = extract_all_story_characters(pages)
    if not characters:
        raise ValueError("No @character tags found in prompts.")

    character_to_keys: dict[str, list[str]] = {}
    
    for char in characters:
        display_name = char["display_name"]
        name_key = char["name"] # normalized name with spaces, e.g. "syed abdul rehem"
        
        # Try multiple variations for the S3 key
        keys = character_keys_map.get(name_key) # 1. Direct match (spaces)
        if not keys:
            underscore_key = name_key.replace(" ", "_")
            keys = character_keys_map.get(underscore_key) # 2. Underscores
        if not keys:
            keys = character_keys_map.get(slugify_name(display_name)) # 3. Slugified
        
        if not keys:
            raise ValueError(f"No reference images found for character '{display_name}'.")
            
        # S3 keys should ideally be sorted by their index if named correctly (handled during list by core/s3 if needed,
        # but here we'll just take them as is or apply a basic sort).
        keys.sort()
        character_to_keys[name_key] = keys
            
    return character_to_keys


def build_reference_binding(
    characters: list[dict[str, str]],
    character_to_keys: dict[str, list[str]],
    max_images: int = MAX_REFERENCE_IMAGES,
) -> tuple[list[str], str]:
    flat_keys: list[str] = []
    lines: list[str] = []
    current_index = 1

    for char in characters:
        keys = character_to_keys.get(char["name"], [])
        if not keys or len(flat_keys) >= max_images:
            continue

        remaining_slots = max_images - len(flat_keys)
        selected_keys = keys[:remaining_slots]
        start = current_index
        flat_keys.extend(selected_keys)
        end = current_index + len(selected_keys) - 1

        if start == end:
            lines.append(f"Reference image {start} = {char['display_name']}")
        else:
            lines.append(f"Reference images {start}-{end} = {char['display_name']}")

        current_index = end + 1

    return flat_keys, "\n".join(lines)


def build_description_lock(characters: list[dict[str, str]]) -> str:
    lines = []
    for char in characters:
        if char["description"]:
            lines.append(f"{char['display_name']}: {char['description']}")
    return "\n".join(lines)

# build_final_prompt logic is now fully async and database-backed (defined below)

IDENTITY_LOCK_FALLBACK = """MANDATORY IDENTITY LOCK: Use the attached reference images as the SOLE source of truth for character appearance.
Ignore any default model assumptions about the names or genders. Refer ONLY to the visual features in the images.

--- CHARACTER BINDING CONFIGURATION ---
{{ binding_text }}

{% if description_lock %}
PHYSICAL TRAITS LOCK:
{{ description_lock }}

Follow both the reference images AND the physical descriptions strictly.
Maintain consistent gender, racial identity, hair length, and facial structure across all frames.
{% else %}
Maintain consistent gender, racial identity, and facial structure from the images exclusively.
{% endif %}

{% if attire_lock %}
--- CLOTHING & ATTIRE LOCK (NON-NEGOTIABLE) ---
The following characters are wearing PROTECTED ATTIRE. Their clothing MUST be reproduced EXACTLY 
as described below in every image — no substitutions, simplifications, or omissions are permitted.
This overrides all scene-context clothing decisions.

{{ attire_lock }}

DO NOT change, replace, or omit any element of the attire described above.
Religious garments, uniforms, and cultural dress are PART OF THE CHARACTER'S IDENTITY.
{% endif %}

--- REFERENCE PRIORITY — READ BEFORE THE SCENE ---
The reference photos bound above are your SOLE SOURCE OF TRUTH for how each character looks.
Even if the scene description below implies different hair, age, gender, skin tone, or body type,
the REFERENCE PHOTO ALWAYS WINS. Render what the reference shows, not what the text implies.
Do NOT let vocabulary in the scene (e.g. "young man", "little boy", "dark hair") override the reference.

--- SCENE REQUEST ---
{{ cleaned_scene_prompt }}

--- RE-ANCHOR TO REFERENCE — READ AFTER THE SCENE ---
You have read the scene. Now look back at the reference photos before generating.
Your task: place those EXACT people from the reference photos into this scene.
Every character must look like their reference photo — same face, same age, same build, same features.
Do NOT drift from the reference based on anything in the scene description above.

--- FINAL INSTRUCTIONS ---
PRESERVE: facial identity, hair style, build, EXACT GENDER, EXACT AGE, and all locked attire from reference images.
DO NOT: swap identities, merge faces, hallucinate random features, or change protected clothing.
DO NOT: de-age or age-up any character. The reference image shows their ACTUAL age — reproduce it exactly.
DO NOT: generate children or minors for any character unless the reference photo clearly shows a child.
If a reference photo shows an adult, ALWAYS generate an adult regardless of what the story text implies about relationships (e.g., even if the story calls someone "son" or "child", reproduce the adult face from the reference).
Each named character in the scene request MUST appear EXACTLY ONCE.
DO NOT add any extra people, bystanders, background figures, or unnamed characters beyond those explicitly listed in the scene request.
Maintain realistic anatomy, natural skin textures, and cinematic lighting continuity."""

def build_attire_lock(characters: list[dict[str, str]], character_attire_map: dict[str, str]) -> str:
    """
    Build the CLOTHING & ATTIRE LOCK block.

    For each character whose normalised name has an entry in *character_attire_map*,
    a bullet is added that explicitly states the locked clothing descriptor.
    Returns an empty string when no characters have protected attire.
    """
    lines = []
    for char in characters:
        descriptor = character_attire_map.get(char["name"], "")
        if descriptor:
            lines.append(f"- {char['display_name']}: {descriptor}")
    return "\n".join(lines)


async def build_final_prompt(
    raw_prompt: str,
    character_to_keys: dict[str, list[str]],
    character_attire_map: dict[str, str] | None = None,
) -> tuple[str, list[str]]:
    """
    Constructs the final complex prompt with identity locks and reference bindings.
    Utilises a database-backed Jinja2 template for the system logic.
    """
    characters = parse_character_tags(raw_prompt)
    if not characters:
        return raw_prompt, []

    selected_keys, binding_text = build_reference_binding(characters, character_to_keys)
    if not selected_keys:
        raise ValueError("No reference images could be attached for this prompt.")

    description_lock = build_description_lock(characters)
    cleaned_scene_prompt = replace_tag_with_name(raw_prompt)
    attire_lock = build_attire_lock(characters, character_attire_map or {})

    final_prompt = await render_prompt(
        PromptKeys.IMAGE_IDENTITY_LOCK,
        fallback_content=IDENTITY_LOCK_FALLBACK,
        binding_text=binding_text,
        description_lock=description_lock,
        attire_lock=attire_lock,
        cleaned_scene_prompt=cleaned_scene_prompt
    )

    return final_prompt, selected_keys


async def optimized_s3_image_to_data_uri(
    key: str,
    *,
    max_dimension: int = DEFAULT_REFERENCE_MAX_DIMENSION,
    jpeg_quality: int = DEFAULT_REFERENCE_JPEG_QUALITY,
) -> str:
    """Download from S3 into memory, then compress and resize."""
    from core.s3 import download_file_to_bytes
    
    def _sync_process(image_bytes: bytes):
        with Image.open(io.BytesIO(image_bytes)) as image:
            working = image.copy()

        # Resize large inputs while preserving aspect ratio.
        if max_dimension > 0:
            working.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)

        has_alpha = working.mode in {"RGBA", "LA"} or (
            working.mode == "P" and "transparency" in working.info
        )
        output_buffer = io.BytesIO()

        if has_alpha:
            background = Image.new("RGB", working.size, (255, 255, 255))
            if working.mode != "RGBA":
                working = working.convert("RGBA")
            background.paste(working, mask=working.getchannel("A"))
            background.save(output_buffer, format="JPEG", quality=jpeg_quality, optimize=True)
            mime_type = "image/jpeg"
        else:
            if working.mode not in {"RGB", "L"}:
                working = working.convert("RGB")
            elif working.mode == "L":
                working = working.convert("RGB")
            working.save(output_buffer, format="JPEG", quality=jpeg_quality, optimize=True)
            mime_type = "image/jpeg"

        encoded = base64.b64encode(output_buffer.getvalue()).decode("utf-8")
        return f"data:{mime_type};base64,{encoded}"
    
    try:
        # download_file_to_bytes needs to be added to core.s3 if not there, or we use a wrapper.
        # Check: client.get_object(Bucket=bucket, Key=key)['Body'].read()
        image_bytes = await asyncio.to_thread(download_file_to_bytes, key)
        return await asyncio.to_thread(_sync_process, image_bytes)
    except Exception as e:
        logger.error(f"Failed to process S3 image {key}: {e}")
        raise


# optimized_image_file_to_data_uri is redundant.


async def _retry_operation(
    operation,
    *,
    attempts: int = 3,
    base_delay_seconds: float = 0.5,
    max_delay_seconds: float = 3.0,
) -> Any:
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except Exception as exc:
            last_exc = exc
            if attempt >= attempts:
                break
            await asyncio.sleep(min(max_delay_seconds, base_delay_seconds * (2 ** (attempt - 1))))
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Retry operation failed without an exception.")


def normalize_preprocess_output_format(output_format: str) -> tuple[str, str]:
    normalized = normalize_processed_output_format(output_format).lower()
    if normalized == "jpeg":
        extension = ".jpg"
    else:
        extension = SUPPORTED_PREPROCESS_OUTPUT_FORMATS[normalized]
    if normalized not in SUPPORTED_PREPROCESS_OUTPUT_FORMATS:
        supported = ", ".join(sorted(SUPPORTED_PREPROCESS_OUTPUT_FORMATS))
        raise ValueError(f"Unsupported output_format '{output_format}'. Use one of: {supported}.")
    return normalized, extension


async def _render_preprocessed_image(
    image_bytes: bytes,
    *,
    output_format: str,
    remove_background: bool,
    pad_square: bool,
    resize_to: int | None,
    background_color: str | tuple[int, int, int] | list[int] | None,
    keep_transparency: bool,
) -> tuple[bytes, int, int]:
    """Asynchronously process image using asyncio.to_thread."""
    def _sync_process():
        rendered_bytes = process_image(
            image_bytes,
            remove_background=remove_background,
            pad_square=pad_square,
            resize_to=resize_to,
            background_color=background_color,
            output_format=output_format,
            keep_transparency=keep_transparency,
        )
        with Image.open(io.BytesIO(rendered_bytes)) as processed_image:
            width, height = processed_image.size
        return rendered_bytes, width, height

    try:
        return await asyncio.to_thread(_sync_process)
    except ValueError:
        raise
    except OSError as exc:
        raise ValueError(f"Could not process uploaded image: {exc}") from exc
    except Exception as exc:
        raise ValueError(f"Could not process uploaded image: {exc}") from exc


async def _next_character_sequence_index(character_name: str, destination_dir: str) -> int:
    """Asynchronous index lookup."""
    def _sync_lookup():
        target_slug = slugify_name(character_name)
        if not target_slug:
            raise ValueError("character_name must contain at least one letter or number.")

        if not os.path.isdir(destination_dir):
            return 1

        max_index = 0
        for filename in os.listdir(destination_dir):
            path = os.path.join(destination_dir, filename)
            if not os.path.isfile(path):
                continue

            ext = os.path.splitext(filename)[1].lower()
            if ext not in SUPPORTED_IMAGE_EXTENSIONS:
                continue

            basename = os.path.splitext(filename)[0]
            sequence = _extract_character_sequence_index(basename, target_slug)
            if sequence is not None:
                max_index = max(max_index, sequence)

        return max_index + 1 if max_index else 1
        
    return await asyncio.to_thread(_sync_lookup)


async def save_preprocessed_reference_images(
    uploads: list[dict[str, Any]],
    *,
    character_name: str,
    destination_dir: str,
    output_format: str = "png",
    remove_background: bool = True,
    pad_square: bool = True,
    resize_to: int | None = None,
    background_color: str | tuple[int, int, int] | list[int] | None = None,
    keep_transparency: bool = False,
) -> list[dict[str, Any]]:
    if not uploads:
        raise ValueError("At least one image file is required.")

    normalized_format, extension = normalize_preprocess_output_format(output_format)
    destination_dir = os.path.abspath(destination_dir)
    await asyncio.to_thread(os.makedirs, destination_dir, exist_ok=True)

    base_slug = slugify_name(character_name)
    if not base_slug:
        raise ValueError("character_name must contain at least one letter or number.")

    next_index = await _next_character_sequence_index(character_name, destination_dir)
    saved_files: list[dict[str, Any]] = []

    for upload in uploads:
        original_filename = upload.get("filename", "") or "upload"
        image_bytes = upload.get("content", b"")
        if not image_bytes:
            raise ValueError(f"Uploaded file '{original_filename}' is empty.")

        rendered_bytes, width, height = await _retry_operation(
            lambda: _render_preprocessed_image(
                image_bytes,
                output_format=normalized_format,
                remove_background=remove_background,
                pad_square=pad_square,
                resize_to=resize_to,
                background_color=background_color,
                keep_transparency=keep_transparency,
            )
        )

        basename = base_slug if next_index == 1 else f"{base_slug}_{next_index}"
        saved_filename = f"{basename}{extension}"
        saved_path = os.path.join(destination_dir, saved_filename)

        def _write_file():
            with open(saved_path, "wb") as file_obj:
                file_obj.write(rendered_bytes)
        
        await asyncio.to_thread(_write_file)

        saved_files.append(
            {
                "original_filename": original_filename,
                "saved_filename": saved_filename,
                "saved_path": saved_path,
                "width": width,
                "height": height,
                "output_format": normalized_format,
                "size_bytes": len(rendered_bytes),
            }
        )
        next_index += 1

    return saved_files


async def encode_url_to_base64(image_url: str) -> str:
    client = await get_http_client()
    response = await client.get(
        image_url,
        timeout=httpx.Timeout(
            DEFAULT_DOWNLOAD_TIMEOUT_SECONDS,
            connect=DEFAULT_REQUEST_CONNECT_TIMEOUT_SECONDS
        ),
    )
    response.raise_for_status()
    return base64.b64encode(response.content).decode("utf-8")


def _extract_data_uri_base64(value: str) -> str | None:
    if value.startswith("data:") and ";base64," in value:
        return value.split(";base64,", 1)[1].strip()
    return None


def _looks_like_base64(value: str) -> bool:
    if len(value) < 64:
        return False
    stripped = "".join(value.split())
    try:
        base64.b64decode(stripped, validate=True)
    except (ValueError, binascii.Error):
        return False
    return True


def _collect_output_candidates(output: Any) -> list[str]:
    candidates: list[str] = []

    def add_candidate(value: Any) -> None:
        if isinstance(value, str) and value.strip():
            candidates.append(value.strip())

    if isinstance(output, str):
        add_candidate(output)
    elif isinstance(output, dict):
        for key in (
            "result",
            "image",
            "image_url",
            "url",
            "base64",
            "image_base64",
            "output_base64",
            "output_url",
        ):
            add_candidate(output.get(key))

        images = output.get("images")
        if isinstance(images, list):
            for item in images:
                candidates.extend(_collect_output_candidates(item))

    return candidates


class RunpodNanoBananaClient:
    def __init__(self, api_key: str, endpoint_id: str) -> None:
        if not api_key:
            raise ValueError("RUNPOD_API_KEY is required.")
        if not endpoint_id:
            raise ValueError("RUNPOD_ENDPOINT_ID is required.")

        self.run_url = f"https://api.runpod.ai/v2/{endpoint_id}/run"
        self.status_url = f"https://api.runpod.ai/v2/{endpoint_id}/status"
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        self.submit_timeout = httpx.Timeout(
            float(settings.RUNPOD_SUBMIT_TIMEOUT_SECONDS),
            connect=DEFAULT_REQUEST_CONNECT_TIMEOUT_SECONDS
        )
        self.status_timeout = httpx.Timeout(
            float(settings.RUNPOD_STATUS_TIMEOUT_SECONDS),
            connect=DEFAULT_REQUEST_CONNECT_TIMEOUT_SECONDS
        )
        self.submit_retries = settings.RUNPOD_SUBMIT_RETRIES

    async def submit_job(
        self,
        *,
        prompt: str,
        images: list[str],
        resolution: str,
        aspect_ratio: str,
        output_format: str,
        enable_base64_output: bool,
    ) -> str:
        payload = {
            "input": {
                "prompt": prompt,
                "images": images,
                "resolution": resolution,
                "aspect_ratio": aspect_ratio,
                "output_format": output_format,
                "enable_sync_mode": False,
                "enable_base64_output": enable_base64_output,
                "enable_safety_checker": False,
            }
        }
        request_body = json.dumps(payload, separators=(",", ":"))
        payload_size_mb = len(request_body.encode("utf-8")) / (1024 * 1024)

        client = await get_http_client()
        last_error: Exception | None = None
        for attempt in range(1, self.submit_retries + 2):
            try:
                response = await client.post(
                    self.run_url,
                    content=request_body,
                    headers=self.headers,
                    timeout=self.submit_timeout,
                )
                if not response.is_success:
                    logger.error(
                        "RunPod submit failed | status=%s payload_mb=%.2f body=%s",
                        response.status_code,
                        payload_size_mb,
                        response.text,
                    )
                    response.raise_for_status()
                break
            except httpx.RequestError as exc:
                last_error = exc
                logger.warning(
                    "RunPod submit attempt failed | attempt=%s payload_mb=%.2f error=%s",
                    attempt,
                    payload_size_mb,
                    exc,
                )
                if attempt >= self.submit_retries + 1:
                    raise RuntimeError(
                        f"RunPod submit failed after {attempt} attempts "
                        f"(payload {payload_size_mb:.2f} MB): {exc}"
                    ) from exc
                await asyncio.sleep(min(2 * attempt, 5))

        if last_error is not None:
            logger.info("RunPod submit recovered after retry | payload_mb=%.2f", payload_size_mb)

        data = response.json()
        job_id = data.get("id")
        if not job_id:
            raise RuntimeError(f"Could not find job id in response: {data}")
        return job_id

    async def poll_status(
        self,
        job_id: str,
        *,
        poll_interval: int = 4,
        max_wait_seconds: int = 900,
    ) -> dict[str, Any]:
        start = time.time()
        client = await get_http_client()
        while True:
            response = await client.get(
                f"{self.status_url}/{job_id}",
                headers=self.headers,
                timeout=self.status_timeout,
            )
            response.raise_for_status()
            data = response.json()
            status = str(data.get("status", "")).upper()

            if status == "COMPLETED":
                return data
            if status in {"FAILED", "CANCELLED", "TIMED_OUT"}:
                raise RuntimeError(f"Job {job_id} ended with status {status}: {data}")
            if time.time() - start > max_wait_seconds:
                raise TimeoutError(f"Job {job_id} exceeded max wait time.")

            logger.info("RunPod job pending | job_id=%s status=%s", job_id, status)
            await asyncio.sleep(poll_interval)

    @staticmethod
    def extract_output_artifacts(status_response: dict[str, Any]) -> tuple[str | None, str | None]:
        output = status_response.get("output", {})
        output_base64: str | None = None
        output_url: str | None = None

        for value in _collect_output_candidates(output):
            if value.startswith("http") and output_url is None:
                output_url = value
                continue

            data_uri_base64 = _extract_data_uri_base64(value)
            if data_uri_base64 and output_base64 is None:
                output_base64 = data_uri_base64
                continue

            if _looks_like_base64(value) and output_base64 is None:
                output_base64 = "".join(value.split())

        return output_base64, output_url

async def _retry_operation(
    coro_func,
    *args,
    max_attempts: int = 3,
    initial_delay: float = 2.0,
    backoff_factor: float = 2.0,
    operation_name: str = "Operation",
    **kwargs
):
    """Generic async retry helper with exponential backoff."""
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await coro_func(*args, **kwargs)
        except Exception as e:
            last_exc = e
            if attempt == max_attempts:
                break
            
            delay = initial_delay * (backoff_factor ** (attempt - 1))
            logger.warning(
                "%s failed (attempt %d/%d). Retrying in %.1fs... Error: %s",
                operation_name, attempt, max_attempts, delay, e
            )
            await asyncio.sleep(delay)
            
    raise last_exc


def get_runpod_client() -> RunpodNanoBananaClient:
    return RunpodNanoBananaClient(
        api_key=settings.RUNPOD_API_KEY.strip(),
        endpoint_id=settings.RUNPOD_ENDPOINT_ID.strip(),
    )


async def generate_images_for_pages(
    pages: list[Any],
    *,
    user_id: str,
    character_names: list[str],
    resolution: str = "1k",
    aspect_ratio: str = "16:9",
    output_format: str = "png",
) -> list[dict[str, str]]:
    if not pages:
        raise ValueError("pages must not be empty.")

    from utils.s3_fetch import get_character_keys_map, get_character_attire_map
    character_keys_map = await get_character_keys_map(user_id)
    character_to_keys = await build_character_reference_map(pages, character_keys_map)
    # Load attire descriptors in parallel with the above (already awaited above; start this separately)
    character_attire_map = await get_character_attire_map(user_id)
    client_gen = get_runpod_client()
    
    reference_max_dimension = settings.RUNPOD_REFERENCE_MAX_DIMENSION
    reference_jpeg_quality = settings.RUNPOD_REFERENCE_JPEG_QUALITY

    # Limit concurrency to 5 parallel pages
    sem = asyncio.Semaphore(5)

    async def generate_single_page(page):
        async with sem:
            page_num = getattr(page, "page", None)
            raw_prompt = getattr(page, "prompt", None)
            if raw_prompt is None and isinstance(page, dict):
                page_num = page.get("page", page_num)
                raw_prompt = page.get("prompt")
            
            if not isinstance(raw_prompt, str) or not raw_prompt.strip():
                raise ValueError(f"pages entry {page_num!r} is missing a valid prompt.")

            # CLEAN PROMPT: Remove '@' from any name not in character_names.
            cleaned_prompt = clean_unregistered_anchors(raw_prompt, character_names)

            final_prompt, local_keys = await build_final_prompt(
                cleaned_prompt, character_to_keys, character_attire_map
            )
            
            # Parallel download and encode images from S3
            enc_tasks = [
                optimized_s3_image_to_data_uri(
                    key,
                    max_dimension=reference_max_dimension,
                    jpeg_quality=reference_jpeg_quality,
                )
                for key in local_keys
            ]
            encoded_images = await asyncio.gather(*enc_tasks)

            resolved_aspect_ratio = resolve_aspect_ratio(aspect_ratio)
            logger.info(
                "Generating image | page=%s refs=%s resolution=%s aspect_ratio=%s (resolved: %s)",
                page_num,
                len(encoded_images),
                resolution,
                aspect_ratio,
                resolved_aspect_ratio
            )
            
            async def _do_generate():
                jid = await client_gen.submit_job(
                    prompt=final_prompt,
                    images=encoded_images,
                    resolution=resolution,
                    aspect_ratio=resolved_aspect_ratio,
                    output_format=output_format,
                    enable_base64_output=True,
                )
                status_resp = await client_gen.poll_status(jid)
                b64, burl = client_gen.extract_output_artifacts(status_resp)
                if not b64:
                    if not burl: raise RuntimeError(f"No output: {status_resp}")
                    b64 = await encode_url_to_base64(burl)
                return b64, burl

            output_base64, output_url = await _retry_operation(
                _do_generate, operation_name=f"Page {page_num}", max_attempts=3
            )

            item = {"output_base64": output_base64, "page": page_num}
            if output_url:
                item["output_url"] = output_url
            return item

    # Run all pages in parallel
    results_raw = await asyncio.gather(*(generate_single_page(p) for p in pages))
    
    # Sort by page number to maintain order
    results_raw.sort(key=lambda x: x["page"])
    
    return [{"page": r["page"], "output_base64": r["output_base64"], "output_url": r.get("output_url")} for r in results_raw]
