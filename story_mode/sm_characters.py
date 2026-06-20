"""
characters.py — Character image upload / list / delete router.

Upload stores:
  - The processed image at: users/{user_id}/characters/{name}_{id}.png
  - A metadata sidecar at:  users/{user_id}/characters/{name}_{id}_meta.json
    { "desc": "tall, dark hair" }

This means during story generation (POST /quick/generate-s3) you only need
to supply the character NAME — desc is fetched from S3 automatically.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import tempfile
from typing import List, Optional
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from PIL import Image
from pydantic import BaseModel

from utils.moderation import check_multiple_texts

from story_mode.s3 import (
    build_character_key,
    build_character_meta_key,
    build_image_url,
    delete_file_from_s3,
    download_json_from_s3,
    list_character_keys,
    parse_character_key,
    upload_file_to_s3,
    upload_json_to_s3,
)

router = APIRouter(prefix="/sm-characters", tags=["👤 Characters"])

TMP_ROOT = tempfile.gettempdir()


# ── Response Models ───────────────────────────────────────────────────────────

class CharacterInfo(BaseModel):
    character_id: str
    character_name: str
    desc: str
    key: str
    image_url: str


class UploadCharacterResponse(BaseModel):
    character_id: str
    user_id: str
    character_name: str
    desc: str
    image_url: str


class ListCharactersResponse(BaseModel):
    user_id: str
    characters: List[CharacterInfo]


class DeleteCharacterResponse(BaseModel):
    message: str
    key: str


# ── Image Processing ──────────────────────────────────────────────────────────

def _process_image_sync(contents: bytes, max_size: int = 1024) -> bytes:
    """Resize to max_size × max_size, convert to RGB PNG."""
    img = Image.open(io.BytesIO(contents)).convert("RGB")
    img.thumbnail((max_size, max_size), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ── Upload ────────────────────────────────────────────────────────────────────

@router.post(
    "/upload",
    response_model=UploadCharacterResponse,
    summary="Upload a character photo with description — stored in S3",
    description="""
Upload a real photo of a story character (JPEG or PNG).

**Provide `desc` here** — it is stored alongside the image in S3.
When calling `POST /quick/generate-s3`, you only need the character `name`; the description is fetched automatically.

S3 layout:
- Image:    `users/{user_id}/characters/{name}_{id}.png`
- Metadata: `users/{user_id}/characters/{name}_{id}_meta.json`
""",
    openapi_extra={
        "requestBody": {
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "user_id": {
                                "type": "string",
                                "description": "Your unique user ID",
                            },
                            "character_name": {
                                "type": "string",
                                "description": "Name of the character, e.g. 'Shashi'",
                            },
                            "desc": {
                                "type": "string",
                                "description": "Visual description — hair, eyes, clothing, etc.",
                                "default": "",
                            },
                            "file": {
                                "type": "string",
                                "format": "binary",
                                "description": "Character photo (JPEG or PNG)",
                            },
                        },
                        "required": ["user_id", "character_name", "file"],
                    }
                }
            }
        }
    },
)
async def upload_character(
    user_id:        str        = Form(...),
    character_name: str        = Form(...),
    desc:           str        = Form(""),
    file:           UploadFile = File(...),
):
    await check_multiple_texts([character_name, desc])
    user_id        = user_id.strip()
    character_name = character_name.strip()
    desc           = desc.strip()

    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")
    if not character_name:
        raise HTTPException(status_code=400, detail="character_name is required")
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=415, detail="file must be an image (JPEG or PNG)")

    contents = await file.read()
    await file.close()

    if not contents:
        raise HTTPException(status_code=400, detail="uploaded file is empty")

    # Process image
    try:
        processed = await asyncio.get_event_loop().run_in_executor(
            None, _process_image_sync, contents
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid image file: {exc}") from exc

    character_id = uuid4().hex
    s3_key       = build_character_key(user_id, character_name, character_id)
    meta_key     = build_character_meta_key(s3_key)

    # Write image to temp file, upload to S3
    tmp_path = os.path.join(TMP_ROOT, f"storymode_{character_id}.png")
    try:
        with open(tmp_path, "wb") as f:
            f.write(processed)
        try:
            image_url = await asyncio.get_event_loop().run_in_executor(
                None, upload_file_to_s3, tmp_path, s3_key, "image/png"
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    # Upload metadata sidecar (desc only)
    try:
        metadata = {"desc": desc, "character_name": character_name}
        await asyncio.get_event_loop().run_in_executor(
            None, upload_json_to_s3, metadata, meta_key
        )
    except Exception:
        # Metadata failure must never block the upload response
        pass

    return UploadCharacterResponse(
        character_id=character_id,
        user_id=user_id,
        character_name=character_name,
        desc=desc,
        image_url=image_url,
    )


# ── List ──────────────────────────────────────────────────────────────────────

@router.get(
    "/list",
    response_model=ListCharactersResponse,
    summary="List all uploaded characters for a user (includes desc)",
)
async def list_characters(user_id: str = Query(..., description="Your unique user ID")):
    user_id = user_id.strip()
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")

    try:
        keys = await asyncio.get_event_loop().run_in_executor(
            None, list_character_keys, user_id
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    characters: List[CharacterInfo] = []
    for key in keys:
        parsed = parse_character_key(key)
        if not parsed:
            continue

        # Load metadata sidecar for desc
        meta_key = build_character_meta_key(key)
        try:
            meta = await asyncio.get_event_loop().run_in_executor(
                None, download_json_from_s3, meta_key
            )
        except Exception:
            meta = None
        meta = meta or {}

        characters.append(CharacterInfo(
            character_id=parsed["character_id"],
            character_name=meta.get("character_name") or parsed["character_name"],
            desc=meta.get("desc", ""),
            key=key,
            image_url=build_image_url(key),
        ))

    return ListCharactersResponse(user_id=user_id, characters=characters)


# ── Delete ────────────────────────────────────────────────────────────────────

@router.delete(
    "/delete",
    response_model=DeleteCharacterResponse,
    summary="Delete a character and its metadata from S3",
)
async def delete_character(
    user_id: str = Query(..., description="Your unique user ID"),
    key:     str = Query(..., description="S3 key from GET /characters/list"),
):
    user_id = user_id.strip()
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")
    if not key:
        raise HTTPException(status_code=400, detail="key is required")

    # Security: ensure the key belongs to this user
    if not key.startswith(f"users/{user_id}/"):
        raise HTTPException(status_code=403, detail="key does not belong to this user_id")

    try:
        await asyncio.get_event_loop().run_in_executor(None, delete_file_from_s3, key)
        # Also delete metadata sidecar if it exists
        meta_key = build_character_meta_key(key)
        try:
            await asyncio.get_event_loop().run_in_executor(None, delete_file_from_s3, meta_key)
        except Exception:
            pass  # sidecar deletion failure is non-fatal
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return DeleteCharacterResponse(message="Character deleted successfully", key=key)
