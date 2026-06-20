"""
HiDream Image Generation API Routes - Gist Previews Only
"""
import logging
from typing import Dict
from fastapi import APIRouter, HTTPException
from api.questionnaire.models import GistPreviewRequest
from .service import generate_preview_images_from_gist

logger = logging.getLogger("storybook_api")
router = APIRouter()

@router.post("/gist/preview-images")
async def gist_preview_images(payload: GistPreviewRequest) -> Dict:
    """Generate preview images from gist"""
    logger.info(
        "Flux preview images called | user_id=%s | genres=%s",
        payload.user_id,
        payload.genres
    )
    try:
        images = await generate_preview_images_from_gist(payload.gist)
        logger.info(
            "Flux preview images completed | user_id=%s | count=%s",
            payload.user_id,
            len(images or [])
        )
        return {
            "user_id": payload.user_id,
            "genres": payload.genres,
            "images": images
        }
    except Exception as e:
        logger.exception("Gist image generation failed: %s", e)
        raise HTTPException(
            status_code=503,
            detail="Preview image generation is temporarily unavailable"
        ) from e
