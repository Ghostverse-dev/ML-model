import asyncio
import logging
from pathlib import Path
from uuid import uuid4
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, Query
from pydantic import BaseModel

from core.s3 import build_character_key, upload_file_to_s3, build_attire_meta_key, upload_json_to_s3
from utils.image import process_image
from .service import list_user_characters, delete_user_character
from .attire_detector import detect_character_attire
from utils.moderation import check_text_safety

router = APIRouter(prefix="/characters", tags=["Characters"])
logger = logging.getLogger("story_api.characters")

TMP_ROOT = "/tmp"

class CharacterInfo(BaseModel):
    name: str
    id: str
    key: str
    url: str

class ListCharactersResponse(BaseModel):
    user_id: str
    characters: List[CharacterInfo]

class UploadCharacterResponse(BaseModel):
    character_id: str
    user_id: str
    character_name: str
    image_url: str
    attire_descriptor: str = ""   # non-empty when protected attire is detected

class DeleteCharacterResponse(BaseModel):
    message: str
    key: str

@router.post(
    "/upload",
    response_model=UploadCharacterResponse,
    openapi_extra={
        "requestBody": {
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "user_id": {"type": "string"},
                            "character_name": {"type": "string"},
                            "file": {"type": "string", "format": "binary"},
                        },
                        "required": ["user_id", "character_name", "file"],
                    }
                }
            }
        }
    },
)
async def upload_character(
    user_id: str = Form(...),
    character_name: str = Form(...),
    file: UploadFile = File(...),
):
    await check_text_safety(character_name)
    user_id = user_id.strip()
    character_name = character_name.strip()
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")
    if not character_name:
        raise HTTPException(status_code=400, detail="character_name is required")

    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=415, detail="file must be an image")

    character_id = uuid4().hex
    s3_key = build_character_key(user_id, character_name, character_id)

    tmp_dir = Path(TMP_ROOT)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"upload_{character_id}.png"

    try:
        contents = await file.read()
        if not contents:
            raise HTTPException(status_code=400, detail="uploaded file is empty")
        try:
            processed = await asyncio.to_thread(
                process_image,
                contents,
                remove_background=True,
                pad_square=True,
                resize_to=None,
                background_color=None,
                output_format="PNG",
                keep_transparency=False,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail="invalid image file") from exc

        tmp_path.write_bytes(processed)

        try:
            image_url = await asyncio.to_thread(upload_file_to_s3, str(tmp_path), s3_key, content_type="image/png")
        except RuntimeError as exc:
            logger.exception("S3 upload failed")
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        await file.close()

    # ── Attire detection (runs after S3 upload, never blocks the response on failure) ──
    attire_descriptor = ""
    try:
        attire_result = await detect_character_attire(contents)
        if attire_result["is_protected"] and attire_result["descriptor"]:
            attire_descriptor = attire_result["descriptor"]
            meta_key = build_attire_meta_key(s3_key)
            await asyncio.to_thread(
                upload_json_to_s3,
                {
                    "is_protected": True,
                    "attire_type": attire_result["attire_type"],
                    "descriptor": attire_result["descriptor"],
                },
                meta_key,
            )
            logger.info(
                "[ATTIRE] Protected attire detected for character=%r type=%r. Sidecar saved at %r.",
                character_name,
                attire_result["attire_type"],
                meta_key,
            )
    except Exception as exc:
        # Detection failure must never fail the upload
        logger.warning("[ATTIRE] Detection failed for character=%r: %s", character_name, exc)

    return UploadCharacterResponse(
        character_id=character_id,
        user_id=user_id,
        character_name=character_name,
        image_url=image_url,
        attire_descriptor=attire_descriptor,
    )

@router.get("/list", response_model=ListCharactersResponse)
async def list_characters(user_id: str = Query(...)):
    try:
        characters = await list_user_characters(user_id)
        return ListCharactersResponse(user_id=user_id, characters=characters)
    except Exception as exc:
        logger.exception("Failed to list characters")
        raise HTTPException(status_code=500, detail=str(exc))

@router.delete("/delete", response_model=DeleteCharacterResponse)
async def delete_character(user_id: str = Query(...), key: str = Query(...)):
    try:
        await delete_user_character(user_id, key)
        return DeleteCharacterResponse(message="Character archived successfully", key=key)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except RuntimeError as exc:
        logger.exception("S3 delete failed")
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        logger.exception("Failed to delete character")
        raise HTTPException(status_code=500, detail=str(exc))
