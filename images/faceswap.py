"""
Face Swap Service
"""
import httpx
import base64
import logging
import re
from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from core.config import settings
from core.http_client import get_http_client

logger = logging.getLogger("storybook_api")
router = APIRouter()

def _faceswap_url() -> str:
    # Must be resolved per-request: Mongo config loads during lifespan, after this module is imported.
    return settings.RUNPOD_FACESWAP_URL

async def call_runpod_faceswap(
    source_bytes: bytes,
    target_bytes: bytes,
    source_index: int = -1,
    target_index: int = -1,
    upscale: int = 1,
    codeformer_fidelity: float = 0.5,
    background_enhance: bool = True,
    face_restore: bool = True,
    face_upsample: bool = False,
    output_format: str = "JPEG"
) -> str:
    """Call RunPod faceswap endpoint"""
    payload = {
        "input": {
            "source_image": base64.b64encode(source_bytes).decode(),
            "target_image": base64.b64encode(target_bytes).decode(),
            "source_indexes": str(source_index),
            "target_indexes": str(target_index),
            "background_enhance": background_enhance,
            "face_restore": face_restore,
            "face_upsample": face_upsample,
            "upscale": upscale,
            "codeformer_fidelity": codeformer_fidelity,
            "output_format": output_format
        }
    }

    headers = {
        "Authorization": f"Bearer {settings.RUNPOD_EDITS}",
        "Content-Type": "application/json"
    }

    client_http = await get_http_client()
    try:
        r = await client_http.post(_faceswap_url(), json=payload, headers=headers, timeout=120)
        r.raise_for_status()
    except Exception as e:
        logger.error(f"RunPod FaceSwap request failed: {e}")
        raise RuntimeError(f"RunPod FaceSwap request failed: {e}")

    result = r.json()

    # runsync returns early with the queued job when the swap exceeds its wait window — poll to completion
    if result.get("status") in ("IN_QUEUE", "IN_PROGRESS") and result.get("id"):
        from images.edit import poll_runpod_status
        match = re.search(r"/v2/([^/]+)/", _faceswap_url())
        endpoint_id = match.group(1) if match else ""
        logger.info(f"FaceSwap entering async mode | job_id={result['id']} | endpoint_id={endpoint_id}")
        try:
            result = await poll_runpod_status(result["id"], endpoint_id)
        except Exception as e:
            logger.error(f"RunPod FaceSwap polling failed: {e}")
            raise RuntimeError(f"RunPod FaceSwap polling failed: {e}")

    if "output" not in result or "image" not in result["output"]:
        raise RuntimeError(f"Invalid FaceSwap response: {result}")

    return result["output"]["image"]

@router.post("/faceswap")
async def faceswap_api(
    source: UploadFile = File(...),
    target: UploadFile = File(...),
    source_index: int = Form(-1),
    target_index: int = Form(-1),
    upscale: int = Form(1),
    codeformer_fidelity: float = Form(0.5),
    background_enhance: bool = Form(True),
    face_restore: bool = Form(True),
    face_upsample: bool = Form(False),
    output_format: str = Form("JPEG")
):
    """
    Face swap endpoint
    
    Args:
        source: Source face image
        target: Target image to swap face into
        source_index: Face index in source (-1 for all)
        target_index: Face index in target (-1 for all)
        upscale: Upscale factor (1-4)
        codeformer_fidelity: Face restoration quality (0-1)
        background_enhance: Enhance background
        face_restore: Restore face quality
        face_upsample: Upsample face
        output_format: JPEG or PNG
    """
    logger.info(
        "FaceSwap called | source=%s | target=%s | source_index=%s | target_index=%s | upscale=%s | output_format=%s",
        source.filename,
        target.filename,
        source_index,
        target_index,
        upscale,
        output_format
    )
    try:
        source_bytes = await source.read()
        target_bytes = await target.read()

        image_b64 = await call_runpod_faceswap(
            source_bytes=source_bytes,
            target_bytes=target_bytes,
            source_index=source_index,
            target_index=target_index,
            upscale=upscale,
            codeformer_fidelity=codeformer_fidelity,
            background_enhance=background_enhance,
            face_restore=face_restore,
            face_upsample=face_upsample,
            output_format=output_format
        )

        logger.info("FaceSwap completed | output_format=%s", output_format)
        return {
            "status": "success",
            "image_base64": image_b64
        }

    except Exception as e:
        logger.exception("Face swap failed: %s", e)
        raise HTTPException(
            status_code=503,
            detail="Face swap service is temporarily unavailable"
        )
