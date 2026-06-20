"""
Flux Background Generation Service
"""
import json
import httpx
import asyncio
import time
import base64
import logging
from typing import List, Dict, Optional
from pydantic import BaseModel, Field
from fastapi import APIRouter, HTTPException
from core.config import settings
from core.llm import call_llm
from core.db import render_prompt, PromptKeys
from core.http_client import get_http_client
from utils.image_utils import get_dimensions, get_aspect_ratio
from utils.text_utils import extract_json_from_text
from utils.moderation import is_inappropriate

logger = logging.getLogger("storybook_api")
router = APIRouter()

# Models
class FluxPageIn(BaseModel):
    page: int
    text: str

class FluxRequest(BaseModel):
    pages: List[FluxPageIn]
    orientation: Optional[str] = Field("Landscape", description="Landscape | Portrait | Square")

class FluxPageOut(BaseModel):
    page: int
    flux_prompt: Optional[str] = None
    flux_background_base64: Optional[str] = None
    error: Optional[str] = None

class FluxResponse(BaseModel):
    pages: List[FluxPageOut]
    message: str



def get_flux_dimensions(orientation: str):
    """Get image dimensions based on standardized mapping."""
    return get_dimensions(orientation)

async def call_llm_get_prompts(pages: List[FluxPageIn]) -> Optional[Dict[str, Dict[str, str]]]:
    """
    Call LLM once, parse JSON and return mapping Page -> {"flux_prompt": "..."}
    """
    pages_dict = {f"Page {p.page}": p.text for p in pages}

    system_prompt = await render_prompt(
        PromptKeys.FLUX_BACKGROUND_USER,
        pages_json=json.dumps(pages_dict, ensure_ascii=False)
    )

    user_prompt = json.dumps(pages_dict, ensure_ascii=False)

    try:
        response = await call_llm(
            model=settings.STORY_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0.3,
            purpose="generate_flux_prompts",
        )
        content = response.choices[0].message.content.strip()

        # Remove code fences if any
        if content.startswith("```"):
            content = "\n".join(content.splitlines()[1:-1])

        # Parse JSON
        parsed = extract_json_from_text(content)
        return parsed
        
    except Exception as e:
        logger.error(f"[ERROR] Flux LLM call failed: {e}")
        return None

async def url_to_base64(url: str) -> str:
    """Download image from URL and convert to base64 using the global client."""
    client_http = await get_http_client()
    resp = await client_http.get(url, timeout=60)
    resp.raise_for_status()
    return base64.b64encode(resp.content).decode("utf-8")

async def extract_flux_image_base64(data: dict) -> str:
    """Extract image base64 from FLUX response"""
    try:
        url = data["output"]["result"]
    except Exception:
        raise RuntimeError(f"Invalid FLUX response structure: {data}")

    return await url_to_base64(url)

async def run_runpod_flux(prompt: str, width: int, height: int, aspect_ratio: str, seed: int = -1) -> dict:
    """Run FLUX generation on RunPod using the global client."""
    payload = {
        "input": {
            "prompt": prompt,
            "width": width,
            "height": height,
            "aspect_ratio": aspect_ratio,
            "num_inference_steps": 4,
            "guidance": 3.5,
            "seed": seed,
            "image_format": "png",
            "enable_safety_checker": False,
        }
    }

    headers = {
        "Authorization": f"Bearer {settings.RUNPOD_EDITS}",
        "Content-Type": "application/json"
    }

    client_http = await get_http_client()
    resp = await client_http.post(
        settings.RUNPOD_FLUX_URL,
        json=payload,
        headers=headers,
        timeout=180
    )
    resp.raise_for_status()
    return resp.json()

@router.post("/flux_generate", response_model=FluxResponse)
async def flux_generate(req: FluxRequest):
    """Generate FLUX background images for all pages in parallel"""
    logger.info(
        "Flux generate called | pages=%s | orientation=%s",
        len(req.pages or []),
        req.orientation
    )

    if not req.pages:
        logger.warning("Flux generate failed | reason=no_pages")
        raise HTTPException(status_code=400, detail="No pages provided.")

    # Batch NSFW guard
    combined_text = " ".join([p.text for p in req.pages])
    if is_inappropriate(combined_text):
        raise HTTPException(status_code=400, detail="NSFW content detected.")

    # 1️⃣ LLM call to get prompts
    llm_out = await call_llm_get_prompts(req.pages)
    if not isinstance(llm_out, dict):
        raise HTTPException(status_code=500, detail="LLM failed to return valid JSON.")

    width, height = get_flux_dimensions(req.orientation)

    async def generate_page_flux(p: FluxPageIn) -> FluxPageOut:
        page_key = f"Page {p.page}"
        page_result = FluxPageOut(page=p.page)
        try:
            page_info = llm_out.get(page_key)
            if not page_info or "flux_prompt" not in page_info:
                page_result.error = "LLM did not return prompt for this page."
                return page_result

            flux_prompt = page_info["flux_prompt"]
            page_result.flux_prompt = flux_prompt

            if is_inappropriate(flux_prompt):
                page_result.error = "NSFW prompt generated by LLM."
                return page_result

            # 2️⃣ FLUX image generation
            ar = get_aspect_ratio(req.orientation)
            flux_resp = await run_runpod_flux(flux_prompt, width, height, ar)
            final_b64 = await extract_flux_image_base64(flux_resp)

            page_result.flux_background_base64 = final_b64
            return page_result
        except Exception as e:
            page_result.error = str(e)
            return page_result

    # Parallelize image generation
    tasks = [generate_page_flux(p) for p in req.pages]
    results = await asyncio.gather(*tasks)

    error_count = sum(1 for r in list(results) if r.error is not None)
    nsfw_count = sum(1 for r in list(results) if r.error == "NSFW prompt generated by LLM.")

    logger.info(
        "Flux generate completed | pages=%s | errors=%s | nsfw_skipped=%s",
        len(results),
        error_count,
        nsfw_count
    )
    return FluxResponse(
        pages=list(results),
        message="FLUX.1 Schnell background generation completed"
    )
