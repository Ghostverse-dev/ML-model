"""
utils/s3_fetch.py — Safe, idempotent character image downloader (Async version).
"""
from __future__ import annotations

import os
import re
import shutil
import uuid
import logging
import asyncio
from pathlib import Path
from typing import Tuple, Optional

import httpx
from fastapi import HTTPException
from core.config import settings
from core.s3 import list_character_keys, download_file_from_s3
from core.http_client import get_http_client

logger = logging.getLogger("storybook_api")

# Isolated temp root for this process
# Defined in Settings

# Allow only filesystem-safe characters in path components.
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_name(value: str, fallback: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", value.strip())
    return cleaned or fallback


async def get_request_dir(user_id: str, request_id: str) -> Path:
    """Return (and create) the isolated temp directory asynchronously."""
    path = (
        Path(settings.TMP_ROOT)
        / _safe_name(user_id, "user")
        / _safe_name(request_id, "request")
    )
    await asyncio.to_thread(path.mkdir, parents=True, exist_ok=True)
    return path


async def cleanup_request_dir(path: Path) -> None:
    """Recursively delete the request-scoped temp directory asynchronously."""
    def _sync_cleanup():
        try:
            resolved = path.resolve()
            tmp_root = Path(settings.TMP_ROOT).resolve()
            if resolved != tmp_root and tmp_root in resolved.parents:
                shutil.rmtree(resolved, ignore_errors=True)
        except Exception:
            pass
            
    await asyncio.to_thread(_sync_cleanup)


async def fetch_image_to_tmp(
    image_url: str,
    user_id: str,
    request_id: str,
    character_name: str,
    timeout: Tuple[float, float] = (5.0, 30.0),
) -> Path:
    """Download a character image from a URL into the request-scoped temp dir asynchronously."""
    request_dir = await get_request_dir(user_id, request_id)
    filename = f"{_safe_name(character_name, 'character')}.png"
    dest = request_dir / filename

    if (await asyncio.to_thread(dest.exists)) and (await asyncio.to_thread(lambda: dest.stat().st_size > 0)):
        return dest

    tmp_path = dest.with_suffix(dest.suffix + ".tmp")
    max_retries = 3
    last_err: Exception | None = None
    
    client = await get_http_client()
    for attempt in range(1, max_retries + 1):
        try:
            response = await client.get(
                image_url, 
                timeout=httpx.Timeout(timeout[1], connect=timeout[0])
            )
            response.raise_for_status()
            
            def _write_file():
                with open(tmp_path, "wb") as fh:
                    fh.write(response.content)
                os.replace(str(tmp_path), str(dest))
            
            await asyncio.to_thread(_write_file)
            return dest
        except (httpx.HTTPError, OSError) as e:
            last_err = e
            if attempt < max_retries:
                wait = 2 ** (attempt - 1)
                logger.warning("[FETCH_RETRY] attempt=%d/%d failed for %s. Retrying in %ds...", 
                               attempt, max_retries, character_name, wait)
                await asyncio.sleep(wait)
            else:
                logger.error("[FETCH_FAIL] failed for %s after %d attempts: %s", 
                             character_name, max_retries, e)

    if last_err:
        raise last_err
    return dest


async def prepare_refs_dir(user_id: Optional[str], refs_dir: Optional[str]) -> Tuple[Optional[Path], str]:
    """
    Ensure we have a directory of character reference images asynchronously.
    Parallelizes downloads from S3.
    """
    temp_dir: Optional[Path] = None
    effective_refs_dir = refs_dir or ""
    
    if user_id:
        uid = user_id.strip()
        request_id = uuid.uuid4().hex
        temp_dir = await get_request_dir(uid, request_id)
        try:
            # list_character_keys is currently sync; wrap it
            keys = await asyncio.to_thread(list_character_keys, uid)
            if not keys:
                raise HTTPException(404, f"No reference images found for user {uid} in S3.")
            
            allowed_exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
            
            async def download_one(key):
                filename = os.path.basename(key)
                if not filename or os.path.splitext(filename)[1].lower() not in allowed_exts:
                    return
                dest_path = os.path.join(temp_dir, filename)
                # download_file_from_s3 is sync; wrap it
                await asyncio.to_thread(download_file_from_s3, key, dest_path)

            # Parallel download!
            await asyncio.gather(*(download_one(key) for key in keys))
            
            effective_refs_dir = str(temp_dir)
        except Exception as exc:
            if temp_dir:
                await cleanup_request_dir(temp_dir)
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(503, f"S3 reference fetch failed for user {uid}: {exc}")
            
    return temp_dir, effective_refs_dir


async def get_character_keys_map(user_id: str) -> dict[str, list[str]]:
    """
    Fetch all character keys from S3 for a user and group them by normalized character name.
    """
    from core.s3 import list_character_keys, parse_character_key
    
    uid = user_id.strip()
    keys = await asyncio.to_thread(list_character_keys, uid)
    if not keys:
        return {}
    
    mapping: dict[str, list[str]] = {}
    for key in keys:
        info = parse_character_key(key)
        if info:
            name = info["character_name"] # this is already lowercase from build_character_key / parse
            mapping.setdefault(name, []).append(key)
            
    return mapping


async def get_character_attire_map(user_id: str) -> dict[str, str]:
    """
    Load attire descriptors for all characters that have a sidecar JSON in S3.

    Returns a dict mapping *normalised character name* -> *attire descriptor string*.
    Characters without a sidecar (uploaded before the feature existed) are simply
    absent from the dict — callers should treat a missing key as no protected attire.

    The lookup is fully parallel; a failure to read any single sidecar is logged and
    silently skipped so it never interrupts generation.
    """
    from core.s3 import (
        list_character_keys,
        parse_character_key,
        build_attire_meta_key,
        download_json_from_s3,
    )

    uid = user_id.strip()
    all_keys = await asyncio.to_thread(list_character_keys, uid)

    # Only consider .png image keys (skip any existing .json sidecars in the listing)
    image_keys = [k for k in all_keys if k.endswith(".png")]

    attire_map: dict[str, str] = {}

    async def _load_one(image_key: str) -> None:
        info = parse_character_key(image_key)
        if not info:
            return
        meta_key = build_attire_meta_key(image_key)
        try:
            data = await asyncio.to_thread(download_json_from_s3, meta_key)
            if data and data.get("is_protected") and data.get("descriptor"):
                char_name = info["character_name"]
                # Keep the longest descriptor if multiple images exist for same character
                existing = attire_map.get(char_name, "")
                if len(data["descriptor"]) > len(existing):
                    attire_map[char_name] = data["descriptor"]
        except Exception as exc:
            logger.warning(
                "[ATTIRE_MAP] Failed to load sidecar for key=%r: %s", meta_key, exc
            )

    await asyncio.gather(*(_load_one(k) for k in image_keys))
    return attire_map

