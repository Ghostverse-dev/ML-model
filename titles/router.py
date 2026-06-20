"""
Titles API Routes
"""
import asyncio
import logging
from typing import List, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from .service import generate_titles_internal, generate_tagline_internal
from utils.moderation import check_text_safety

logger = logging.getLogger("storybook_api")
router = APIRouter()

class GenerateTitleRequest(BaseModel):
    story: str
    genre: str = "Family"

class RegenerateTitleRequest(BaseModel):
    story: str
    genre: str = "Family"
    previous_titles: List[str]

class TitleListResponse(BaseModel):
    titles: List[str]
    tagline: Optional[str] = None
    regenerated: bool = False

@router.post("/generate", response_model=TitleListResponse)
async def title_generate(req: GenerateTitleRequest):
    """Generate title and tagline"""
    await check_text_safety(req.story)
    logger.info("Titles generate called | genre=%s", req.genre)
    story = req.story.strip()
    genre = req.genre.strip()

    if not story:
        logger.warning("Titles generate failed | reason=empty_story")
        raise HTTPException(status_code=400, detail="Story text is empty.")

    try:
        titles, tagline = await asyncio.gather(
            generate_titles_internal(story, genre),
            generate_tagline_internal(story, genre),
        )
    except Exception:
        logger.exception("Title generation failed")
        raise HTTPException(status_code=503, detail="Title generation failed. Please try again.")

    logger.info("Titles generate completed | count=%s", len(titles))
    return TitleListResponse(titles=titles, tagline=tagline, regenerated=False)

@router.post("/regenerate", response_model=TitleListResponse)
async def title_regenerate(req: RegenerateTitleRequest):
    """Regenerate titles avoiding previous ones"""
    await check_text_safety(req.story)
    logger.info(
        "Titles regenerate called | genre=%s | previous_titles=%s",
        req.genre,
        len(req.previous_titles or [])
    )
    story = req.story.strip()
    genre = req.genre.strip()

    if not story:
        logger.warning("Titles regenerate failed | reason=empty_story")
        raise HTTPException(status_code=400, detail="Story text is empty.")

    if not req.previous_titles:
        logger.warning("Titles regenerate failed | reason=no_previous_titles")
        raise HTTPException(status_code=400, detail="previous_titles is required.")

    try:
        new_titles, tagline = await asyncio.gather(
            generate_titles_internal(story, genre, avoid_list=req.previous_titles),
            generate_tagline_internal(story, genre),
        )
    except Exception:
        logger.exception("Title regeneration failed")
        raise HTTPException(status_code=503, detail="Title regeneration failed. Please try again.")

    logger.info("Titles regenerate completed | count=%s", len(new_titles))
    return TitleListResponse(titles=new_titles, tagline=tagline, regenerated=True)
