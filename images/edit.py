"""
Image Editing Service (Nano Banana)
"""
import os
import base64
import logging
import uuid
import httpx
import asyncio
import time
import re
from PIL import Image
from pydantic import BaseModel, Field
from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from fastapi.responses import JSONResponse
from core.config import settings
from core.http_client import get_http_client

logger = logging.getLogger("storybook_api")
router = APIRouter()

def _banana_endpoint() -> str:
    # Must be resolved per-request: Mongo config loads during lifespan, after this module is imported.
    return settings.RUNPOD_BANANA_ENDPOINT

async def convert_to_format(image_path: str, desired_format: str) -> str:
    """Convert image to desired format using asyncio.to_thread for PIL."""
    def _sync_convert():
        img = Image.open(image_path).convert("RGB")
        base, _ = os.path.splitext(image_path)
        # PIL needs 'JPEG' for jpg files
        pil_format = "JPEG" if desired_format.lower() in ["jpg", "jpeg"] else desired_format.upper()
        new_path = f"{base}.{desired_format.lower()}"
        img.save(new_path, pil_format)
        return new_path
    
    return await asyncio.to_thread(_sync_convert)

async def encode_image_to_base64(image_path: str) -> str:
    """Encode image file to base64 using asyncio.to_thread."""
    def _sync_encode():
        with open(image_path, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")
    
    return await asyncio.to_thread(_sync_encode)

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

def _get_endpoint_id() -> str:
    """Extract endpoint ID from RunPod URL."""
    match = re.search(r"/v2/([^/]+)/", _banana_endpoint())
    return match.group(1) if match else "banana"

async def poll_runpod_status(job_id: str, endpoint_id: str) -> dict:
    """Poll RunPod job status until completion."""
    status_url = f"https://api.runpod.ai/v2/{endpoint_id}/status/{job_id}"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {settings.RUNPOD_EDITS}"
    }
    client = await get_http_client()
    
    start_time = time.time()
    max_wait = 600  # 10 minutes
    
    while time.time() - start_time < max_wait:
        try:
            response = await client.get(status_url, headers=headers, timeout=30)
        except Exception as e:
            logger.warning("Error during polling: %s", e)
            response = None

        if response is not None:
            if response.status_code == 200:
                data = response.json()
                status = data.get("status")
                if status == "COMPLETED":
                    return data
                elif status in ["FAILED", "CANCELLED", "TIMED_OUT"]:
                    raise Exception(f"RunPod job {status}: {data.get('error', 'Unknown error')}")
                logger.info("RunPod job status: %s | job_id=%s", status, job_id)
            else:
                logger.warning("Polling status check failed | status=%s | body=%s", response.status_code, response.text)

        await asyncio.sleep(5)
        
    raise Exception("RunPod polling timed out")

async def run_banana_edit_with_images(prompt: str, images_b64: list[str], output_format: str) -> dict:
    """Run Nano Banana edit on RunPod with one or more images using httpx with polling and retries."""
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {settings.RUNPOD_EDITS}"
    }

    data = {
        "input": {
            "prompt": prompt,
            "images": images_b64,
            "output_format": output_format,
            "seed": -1,
            "enable_safety_checker": False
        }
    }

    async def _submit():
        client = await get_http_client()
        response = await client.post(_banana_endpoint(), headers=headers, json=data, timeout=120)
        if response.status_code == 200:
            return response.json()
        else:
            raise Exception(f"RunPod Submit Error: {response.status_code} - {response.text}")

    # 1. Submit with retries
    result = await _retry_operation(_submit, operation_name="RunPod Edit Submit")
    
    # 2. Check for sync completion or async transition
    status = result.get("status")
    if status == "COMPLETED" and "output" in result:
        return result
        
    job_id = result.get("id")
    if not job_id:
        # If no status/id but output exists (some sync responses)
        if "output" in result:
            return result
        raise Exception(f"RunPod returned success but no job ID or output: {result}")

    # 3. Poll for result if not completed
    if status != "COMPLETED":
        endpoint_id = _get_endpoint_id()
        logger.info("RunPod entering async mode | job_id=%s | endpoint_id=%s", job_id, endpoint_id)
        result = await poll_runpod_status(job_id, endpoint_id)

    return result

async def run_banana_edit(prompt: str, image_b64: str, output_format: str) -> dict:
    """Run Nano Banana edit on RunPod (single image)."""
    return await run_banana_edit_with_images(prompt, [image_b64], output_format)

async def run_banana_edit_to_base64(
    prompt: str,
    image_b64: str,
    output_format: str,
    reference_b64: str | None = None
) -> str:
    """
    Run Nano Banana edit and return the edited image as base64 (no data URI).
    """
    normalized = normalize_base64_image(image_b64)
    if not normalized:
        raise ValueError("image_b64 is required")

    images = [normalized]
    if reference_b64:
        ref_norm = normalize_base64_image(reference_b64)
        if ref_norm:
            images.append(ref_norm)

    try:
        result = await run_banana_edit_with_images(prompt, images, output_format)
    except Exception as e:
        if reference_b64:
            logger.warning("Reference edit failed; falling back to single image | error=%s", e)
            result = await run_banana_edit_with_images(prompt, [normalized], output_format)
        else:
            raise
    output_url = result.get("output", {}).get("result")
    if not output_url:
        raise RuntimeError("Model returned no result URL")

    client = await get_http_client()
    resp = await client.get(output_url, timeout=60)
    resp.raise_for_status()
    return base64.b64encode(resp.content).decode("utf-8")

def normalize_base64_image(image_b64: str) -> str:
    """Normalize base64 image input (strip data URI + whitespace)."""
    if not image_b64:
        return ""
    cleaned = "".join(image_b64.split())
    if cleaned.startswith("data:image"):
        parts = cleaned.split(",", 1)
        if len(parts) == 2:
            cleaned = parts[1]
    return cleaned

def build_cover_title_prompt(title: str) -> str:
    """Build prompt to add a title to a front cover image."""
    safe_title = (title or "").strip().replace('"', "'")
    return (
        "Add the story title text to this FRONT cover image. "
        f'Title: "{safe_title}". '
        "Use elegant, readable typography that matches the illustration style. "
        "Place the title near the top with balanced spacing and strong contrast. "
        "Do NOT add any banner, box, ribbon, badge, or solid band behind the text. "
        "If contrast is needed, use subtle glow, shadow, or outline only. "
        "Do not change the scene, characters, or composition; only add the title text. "
        "No additional words, logos, or watermarks."
        "The title should look like it belongs on the cover, as if it were designed by a professional book cover artist."
        "The title text should be clearly visible and aesthetically integrated with the cover art, enhancing the overall design without overpowering it."
    )

class CoverTitleEditRequest(BaseModel):
    image_base64: str = Field(..., description="Base64-encoded image (PNG/JPEG). Data URI accepted.")
    title: str = Field(..., min_length=1, description="Title text to add to the image.")
    output_format: str | None = Field("png", description="Output format: png or jpeg.")

@router.post("/edit-image")
async def edit_image_api(
    file: UploadFile = File(...),
    prompt: str = Form(...)
):
    """
    Edit an image using Nano-Banana and return Base64 output.
    
    Args:
        file: Image file to edit (JPG, JPEG, PNG)
        prompt: Edit instruction prompt
    
    Returns:
        JSON with result_url and output_base64
    """
    logger.info(
        "Edit image called | filename=%s | prompt_len=%s",
        file.filename,
        len(prompt or "")
    )
    # Save temporary file using async read
    temp_path = file.filename
    contents = await file.read()
    
    def _sync_write():
        with open(temp_path, "wb") as f:
            f.write(contents)
    
    await asyncio.to_thread(_sync_write)

    ext = temp_path.split(".")[-1].lower()
    if ext not in ["jpg", "jpeg", "png"]:
        await asyncio.to_thread(os.remove, temp_path)
        logger.warning("Edit image failed | reason=invalid_extension | ext=%s", ext)
        return JSONResponse(
            {"error": "Only JPG, JPEG, PNG allowed"},
            status_code=400
        )

    output_format = "jpeg" if ext in ["jpg", "jpeg"] else "png"

    # Convert JPEG → JPG
    if ext == "jpeg":
        temp_path = await convert_to_format(temp_path, "jpeg")

    # Encode → Base64
    image_b64 = await encode_image_to_base64(temp_path)

    # Delete original file
    if await asyncio.to_thread(os.path.exists, temp_path):
        await asyncio.to_thread(os.remove, temp_path)

    # Call Nano-Banana
    try:
        result = await run_banana_edit(prompt, image_b64, output_format)
    except Exception as e:
        logger.exception("Banana edit failed: %s", e)
        return JSONResponse({"error": str(e)}, status_code=500)

    output_url = result.get("output", {}).get("result")
    if not output_url:
        logger.error("Edit image failed | reason=no_result_url")
        return JSONResponse(
            {"error": "Model returned no result URL", "raw": result},
            status_code=500
        )

    # Download final image using the global client
    client = await get_http_client()
    resp = await client.get(output_url)
    img_bytes = resp.content

    # Convert to Base64
    output_b64 = base64.b64encode(img_bytes).decode("utf-8")

    logger.info("Edit image completed | filename=%s | output_format=%s", file.filename, output_format)
    return {
        "message": "Image edited successfully!",
        "result_url": output_url,
        "output_base64": output_b64
    }

@router.post("/edit-image-reference")
async def edit_image_reference_api(
    image: UploadFile = File(...),
    reference: UploadFile | None = File(None),
    prompt: str = Form(...)
):
    """
    Edit an image with an OPTIONAL reference image, both uploaded as files.
    """
    logger.info(
        "Edit image-reference called | main_file=%s | ref_file=%s | prompt_len=%s",
        image.filename,
        reference.filename if reference else "None",
        len(prompt or "")
    )

    # Helper to process a single UploadFile
    async def process_upload(file: UploadFile) -> tuple[str, str]:
        contents = await file.read()
        temp_path = f"temp_{uuid.uuid4().hex}_{file.filename}"
        
        def _sync_write():
            with open(temp_path, "wb") as f:
                f.write(contents)
        
        await asyncio.to_thread(_sync_write)

        ext = temp_path.split(".")[-1].lower()
        if ext not in ["jpg", "jpeg", "png"]:
            if os.path.exists(temp_path): os.remove(temp_path)
            raise HTTPException(status_code=400, detail=f"Invalid file extension for {file.filename}")

        output_format = "jpeg" if ext in ["jpg", "jpeg"] else "png"
        if ext == "jpeg":
            temp_path = await convert_to_format(temp_path, "jpeg")

        image_b64 = await encode_image_to_base64(temp_path)
        
        if os.path.exists(temp_path):
            os.remove(temp_path)
            
        return image_b64, output_format

    try:
        # Process main image
        main_b64, main_format = await process_upload(image)
        
        # Process reference image if provided
        images_to_send = [main_b64]
        if reference and reference.filename:
            ref_b64, _ = await process_upload(reference)
            images_to_send.append(ref_b64)

        # Call Nano-Banana with the list of images
        result = await run_banana_edit_with_images(prompt, images_to_send, main_format)
        
        output_url = result.get("output", {}).get("result")
        if not output_url:
            return JSONResponse({"error": "Model returned no result URL", "raw": result}, status_code=500)

        # Download result
        client = await get_http_client()
        resp = await client.get(output_url, timeout=60)
        resp.raise_for_status()
        output_b64 = base64.b64encode(resp.content).decode("utf-8")

        return {
            "message": "Reference image edit completed successfully!",
            "result_url": output_url,
            "output_base64": output_b64
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Reference edit failed: %s", e)
        return JSONResponse({"error": str(e)}, status_code=500)

@router.post("/cover-title")
async def edit_cover_title(req: CoverTitleEditRequest):
    """
    Add a title to a base64 FRONT cover image using Nano-Banana edit.
    """
    title = (req.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required")

    image_b64 = normalize_base64_image(req.image_base64)
    if not image_b64:
        raise HTTPException(status_code=400, detail="image_base64 is required")

    # Validate base64 (helps catch malformed input early)
    try:
        base64.b64decode(image_b64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="image_base64 must be valid base64 data")

    output_format = (req.output_format or "png").strip().lower()
    if output_format == "jpg":
        output_format = "jpeg"
    if output_format not in ("png", "jpeg"):
        raise HTTPException(status_code=400, detail="output_format must be png or jpeg")

    prompt = build_cover_title_prompt(title)

    logger.info(
        "Edit cover-title called | title_len=%s | image_len=%s | output_format=%s",
        len(title),
        len(image_b64),
        output_format
    )

    try:
        result = await run_banana_edit(prompt, image_b64, output_format)
    except Exception as e:
        logger.exception("Banana cover-title edit failed: %s", e)
        return JSONResponse({"error": str(e)}, status_code=500)

    output_url = result.get("output", {}).get("result")
    if not output_url:
        logger.error("Cover-title edit failed | reason=no_result_url")
        return JSONResponse(
            {"error": "Model returned no result URL", "raw": result},
            status_code=500
        )

    try:
        client = await get_http_client()
        resp = await client.get(output_url, timeout=60)
        resp.raise_for_status()
        img_bytes = resp.content
    except Exception as e:
        logger.exception("Cover-title download failed: %s", e)
        return JSONResponse({"error": "Failed to download edited image"}, status_code=500)

    output_b64 = base64.b64encode(img_bytes).decode("utf-8")

    return {
        "message": "Cover title edited successfully!",
        "result_url": output_url,
        "output_base64": output_b64
    }
