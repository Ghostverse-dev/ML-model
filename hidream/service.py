import logging
import random
import asyncio
import base64
from typing import Dict
from core.config import settings
from core.llm import call_llm
from core.db import get_prompt, PromptKeys
from core.http_client import get_http_client
from utils.image_utils import get_dimensions, get_aspect_ratio

logger = logging.getLogger("storybook_api")

def _flux_headers() -> dict:
    return {
        "Authorization": f"Bearer {settings.RUNPOD_EDITS}",
        "Content-Type": "application/json",
    }

async def generate_image_prompt_from_gist(gist: str) -> str:
    """Generate image prompt from gist"""
    try:
        response = await call_llm(
            model=settings.STORY_MODEL,
            messages=[
                {"role": "system", "content": await get_prompt(PromptKeys.GIST_IMAGE_SYSTEM)},
                {"role": "user", "content": gist},
            ],
            temperature=0.3,
            purpose="generate_gist_image_prompt",
        )

        prompt = response.choices[0].message.content.strip()
        if len(prompt) < 50:
            raise RuntimeError("Invalid image prompt from gist")

        return prompt
    except Exception as e:
        logger.exception("generate_image_prompt_from_gist failed: %s", e)
        raise

def get_gist_dimensions(orientation: str):
    """Get dimensions for gist preview images using standardized mapping."""
    return get_dimensions(orientation)

async def url_to_base64(url: str) -> str:
    """Download image from URL and convert to base64 using the global client."""
    client_http = await get_http_client()
    resp = await client_http.get(url, timeout=60)
    resp.raise_for_status()
    return base64.b64encode(resp.content).decode("utf-8")

async def generate_gist_image(prompt: str, width: int, height: int, aspect_ratio: str, seed: int) -> str:
    """Generate single gist image using Flux (RUNPOD_FLUX_URL)."""
    client_http = await get_http_client()
    payload = {
        "input": {
            "prompt": prompt,
            "width": width,
            "height": height,
            "aspect_ratio": aspect_ratio,
            "num_inference_steps": 4,
            "guidance": 3.5,
            "seed": seed,
            "image_format": "png"
        }
    }
    
    try:
        r = await client_http.post(
            settings.RUNPOD_FLUX_URL,
            json=payload,
            headers=_flux_headers(),
            timeout=180
        )
        r.raise_for_status()
        data = r.json()
        
        # Flux runsync returns results directly in output.result
        url = data.get("output", {}).get("result")
        if not url:
            raise RuntimeError(f"Flux did not return a result URL: {data}")
            
        return await url_to_base64(url)
    except Exception as e:
        logger.exception("generate_gist_image (Flux) failed: %s", e)
        raise

async def generate_preview_images_from_gist(gist: str) -> Dict:
    """Generate preview images for all orientations in parallel"""
    try:
        prompt = await generate_image_prompt_from_gist(gist)
        seed = random.randint(1, 2**31 - 1)

        async def generate_with_error_handling(o):
            w, h = get_gist_dimensions(o)
            ar = get_aspect_ratio(o)
            try:
                base64_data = await generate_gist_image(prompt, w, h, ar, seed)
                return o, {"width": w, "height": h, "base64": base64_data}
            except Exception as e:
                return o, {"width": w, "height": h, "error": str(e)}

        orientations = ("landscape", "portrait", "square")
        tasks = [generate_with_error_handling(o) for o in orientations]
        results = await asyncio.gather(*tasks)

        return dict(results)
    except Exception as e:
        logger.exception("generate_preview_images_from_gist failed: %s", e)
        raise
