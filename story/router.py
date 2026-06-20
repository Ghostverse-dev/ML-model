"""
Story Generation Router
"""
import logging
import os
from typing import List, Optional
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .models import (
    StoryTextRequest, StoryTextResponse, PageTextOnly,
    StoryPromptsRequest, StoryPromptsResponse, PageWithPrompt,
    StoryHtmlRequest, StoryHtmlResponse, PageWithHtml,
    RegenerateTextRequest, RegenerateTextResponse,
    RegeneratePromptRequest, RegeneratePromptResponse,
    RegenerateHtmlRequest, RegenerateHtmlResponse,
    RegenerateTextHtmlRequest,
    StoryImagesRequest, GeneratedImageResponse, ImageGenerationPage,
    RegenerateImageRequest, StoryFullRequest, StoryFullResponse
)
from .service import (
    generate_story_text, regenerate_story_text_page,
    generate_prompts, regenerate_prompt_page,
    generate_html, regenerate_html_page,
    generate_full_story, regenerate_text_html_page
)
from images.service import generate_images_for_pages
from core.s3 import list_character_keys, download_file_from_s3
from utils.subject_utils import SUBJECT_MAPPING
from utils.text_utils import remove_stage_directions
from utils.moderation import check_multiple_texts

logger = logging.getLogger("story_api")
router = APIRouter()

@router.get("/subjects")
async def get_subjects():
    """
    Returns the list of available story subjects (e.g., Myself, My Parent, etc.)
    """
    return list(SUBJECT_MAPPING.keys())

@router.get("/subject-options")
async def get_subject_options():
    """
    Returns the mapping of story subjects to their context questions and options.
    """
    return SUBJECT_MAPPING

@router.post("/generate-text", response_model=StoryTextResponse)
async def story_generate_text(req: StoryTextRequest):
    logger.info("generate-text | user=%s genre=%s pages=%s", req.user_id, req.genre, req.num_pages)
    await check_multiple_texts([req.gist, req.subject_description, *req.character_names])
    if not req.character_names:
        raise HTTPException(400, "character_names must contain at least one name.")
    try:
        raw = await generate_story_text(
            story_gist=req.gist,
            character_names=req.character_names,
            genre=req.genre,
            num_pages=req.num_pages,
            orientation=req.orientation,
            user_id=req.user_id,
            tone=req.tone,
            subject=req.subject,
            subject_description=req.subject_description,
            story_type=req.story_type,
        )
    except Exception as exc:
        logger.exception("generate-text failed")
        raise HTTPException(503, f"Story text generation failed: {exc}")
    return StoryTextResponse(
        pages=[PageTextOnly(page=page_num, text=remove_stage_directions(text)) for page_num, text in raw],
        ready_for_images=True,
        message="Story generated successfully",
    )

@router.post("/generate-prompts", response_model=StoryPromptsResponse)
async def story_generate_prompts(req: StoryPromptsRequest):
    logger.info("generate-prompts | pages=%s art_styles=%s", len(req.pages), req.art_styles)
    if not req.pages:
        raise HTTPException(400, "pages must not be empty.")
    if not req.character_names:
        raise HTTPException(400, "character_names must contain at least one name.")
    if not req.art_styles:
        raise HTTPException(400, "art_styles is required.")
    try:
        raw = await generate_prompts(
            pages=[page.model_dump() for page in req.pages],
            character_names=req.character_names,
            art_styles=req.art_styles,
            orientation=req.orientation,
            gist=req.gist,
        )
    except Exception as exc:
        logger.exception("generate-prompts failed")
        raise HTTPException(503, f"Prompt generation failed: {exc}")
    return StoryPromptsResponse(
        pages=[PageWithPrompt(page=n, text=t, prompt=p) for n, t, p in raw],
        ready_for_images=True,
        message="Story and prompts generated successfully",
    )

@router.post("/generate-html", response_model=StoryHtmlResponse)
async def story_generate_html(req: StoryHtmlRequest):
    logger.info("generate-html | pages=%s genre=%s", len(req.pages), req.genre)
    if not req.pages:
        raise HTTPException(400, "pages must not be empty.")
    try:
        raw = await generate_html(
            pages=[page.model_dump() for page in req.pages],
            genre=req.genre,
        )
    except Exception as exc:
        logger.exception("generate-html failed")
        raise HTTPException(503, f"HTML generation failed: {exc}")
    return StoryHtmlResponse(
        pages=[PageWithHtml(page=n, text=t, prompt=p, html=h) for n, t, p, h in raw],
        ready_for_images=True,
        message="Story and prompts generated successfully",
    )

@router.post("/generate-full", response_model=StoryFullResponse)
async def story_generate_full(req: StoryFullRequest):
    logger.info("generate-full | user=%s genre=%s art=%s", req.user_id, req.genre, req.art_styles)
    await check_multiple_texts([req.gist, req.subject_description, *req.character_names])
    character_genders = (req.memory_state or {}).get("character_genders") or None
    try:
        raw = await generate_full_story(
            gist=req.gist,
            character_names=req.character_names,
            num_pages=req.num_pages,
            art_styles=req.art_styles,
            orientation=req.orientation,
            user_id=req.user_id,
            genre=req.genre,
            tone=req.tone,
            subject=req.subject,
            subject_description=req.subject_description,
            story_type=req.story_type,
            voice_mode=req.voice_mode,
            character_genders=character_genders,
        )
    except Exception as exc:
        logger.exception("generate-full failed")
        raise HTTPException(503, f"Full generation failed: {exc}")
    
    return StoryFullResponse(
        pages=[PageWithHtml(page=n, text=t, prompt=p, html=h) for n, t, p, h in raw],
        ready_for_images=True,
        message="Full story (text, prompts, html) generated successfully",
    )

@router.post("/regenerate-text", response_model=RegenerateTextResponse)
async def story_regenerate_text(req: RegenerateTextRequest):
    logger.info("regenerate-text | target_page=%s", req.target_page)
    await check_multiple_texts([req.gist, req.subject_description, *req.character_names])
    try:
        new_text = await regenerate_story_text_page(
            target_page=req.target_page,
            existing_pages=[p.model_dump() for p in req.existing_pages],
            story_gist=req.gist,
            character_names=req.character_names,
            genre=req.genre,
            orientation=req.orientation,
            user_id=req.user_id,
            tone=req.tone,
            subject=req.subject,
            subject_description=req.subject_description,
            story_type=req.story_type,
        )
    except Exception as exc:
        logger.exception("regenerate-text failed")
        raise HTTPException(503, f"Story text regeneration failed: {exc}")
    return RegenerateTextResponse(page=req.target_page, text=remove_stage_directions(new_text), message="Text regenerated successfully")

@router.post("/regenerate-prompt", response_model=RegeneratePromptResponse)
async def story_regenerate_prompt(req: RegeneratePromptRequest):
    logger.info("regenerate-prompt | target_page=%s", req.target_page)
    if not req.pages:
        raise HTTPException(400, "pages must not be empty.")
    try:
        new_prompt = await regenerate_prompt_page(
            target_page=req.target_page,
            pages=req.pages,
            character_names=req.character_names,
            art_styles=req.art_styles,
            orientation=req.orientation,
            gist=req.gist,
        )
    except Exception as exc:
        logger.exception("regenerate-prompt failed")
        raise HTTPException(503, f"Prompt regeneration failed: {exc}")
    target_page_obj = next((p for p in req.pages if p.page == req.target_page), None)
    current_text = target_page_obj.text if target_page_obj else ""
    return RegeneratePromptResponse(page=req.target_page, text=current_text, prompt=new_prompt, message="Prompt regenerated successfully")

@router.post("/regenerate-html", response_model=RegenerateHtmlResponse)
async def story_regenerate_html(req: RegenerateHtmlRequest):
    logger.info("regenerate-html | target_page=%s", req.target_page)
    try:
        new_html = await regenerate_html_page(
            target_page=req.target_page,
            page=req.page.model_dump(),
            genre=req.genre,
        )
    except Exception as exc:
        logger.exception("regenerate-html failed")
        raise HTTPException(503, f"HTML regeneration failed: {exc}")
    return RegenerateHtmlResponse(page=req.target_page, text=req.page.text, prompt=None, html=new_html, message="HTML regenerated successfully")

@router.post("/regenerate-text-html", response_model=RegenerateHtmlResponse)
async def story_regenerate_text_html(req: RegenerateTextHtmlRequest):
    logger.info("regenerate-text-html | target_page=%s", req.target_page)
    await check_multiple_texts([req.gist, req.subject_description, *req.character_names])
    try:
        new_text, new_html = await regenerate_text_html_page(
            target_page=req.target_page,
            existing_pages=[p.model_dump() for p in req.existing_pages],
            story_gist=req.gist,
            character_names=req.character_names,
            genre=req.genre,
            orientation=req.orientation,
            user_id=req.user_id,
            tone=req.tone,
            subject=req.subject,
            subject_description=req.subject_description,
            story_type=req.story_type,
        )
    except Exception as exc:
        logger.exception("regenerate-text-html failed")
        raise HTTPException(503, f"Text and HTML regeneration failed: {exc}")
    return RegenerateHtmlResponse(
        page=req.target_page,
        text=new_text,
        html=new_html,
        message="Text and HTML regenerated successfully"
    )

@router.post("/generate-images", response_model=List[GeneratedImageResponse], tags=["Images"])
async def story_generate_images(req: StoryImagesRequest):
    logger.info("generate-images | pages=%s user_id=%s orientation=%s", len(req.pages), req.user_id, req.orientation)
    if not req.pages:
        raise HTTPException(400, "pages must not be empty.")
    
    try:
        results = await generate_images_for_pages(
            req.pages, 
            user_id=req.user_id, 
            character_names=req.character_names,
            resolution=req.resolution, 
            aspect_ratio=req.orientation, 
            output_format=req.output_format
        )
    except Exception as exc:
        logger.exception("generate-images failed")
        raise HTTPException(503, f"Image generation failed: {exc}")
        
    return [GeneratedImageResponse(**item) for item in results]

@router.post("/regenerate-image", response_model=GeneratedImageResponse, tags=["Images"])
async def story_regenerate_image(req: RegenerateImageRequest):
    logger.info("regenerate-image | page=%s user_id=%s orientation=%s", req.page, req.user_id, req.orientation)
    
    # 1. Regenerate Prompt
    try:
        new_prompt = await regenerate_prompt_page(
            target_page=req.page,
            pages=req.pages,
            character_names=req.character_names,
            art_styles=req.art_styles,
            orientation=req.orientation,
            gist=req.gist,
        )
    except Exception as exc:
        logger.exception("regenerate-image prompt phase failed")
        raise HTTPException(503, f"Prompt regeneration failed: {exc}")

    # 2. Generate Image
    try:
        results = await generate_images_for_pages(
            [ImageGenerationPage(page=req.page, prompt=new_prompt)], 
            user_id=req.user_id, 
            character_names=req.character_names,
            resolution=req.resolution, 
            aspect_ratio=req.orientation, 
            output_format=req.output_format
        )
    except Exception as exc:
        logger.exception("regenerate-image phase 2 failed")
        raise HTTPException(503, f"Image generation failed: {exc}")
    
    if not results: 
        raise HTTPException(500, "Image regeneration yielded no results.")
    
    return GeneratedImageResponse(
        page=req.page,
        prompt=new_prompt,
        **{k: v for k, v in results[0].items() if k not in ("page", "prompt")}
    )
