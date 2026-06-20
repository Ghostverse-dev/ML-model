import logging
from fastapi import APIRouter, HTTPException
from .models import EnhanceGistRequest, EnhanceGistResponse
from .service import enhance_gist_internal

logger = logging.getLogger("story_api")
router = APIRouter()

@router.post("/enhance", response_model=EnhanceGistResponse)
async def gist_enhance(req: EnhanceGistRequest):
    """
    Enhances raw user text/notes into a rich story gist.
    """
    logger.info("Gist Enhance Request | user_id=%s", req.user_id)
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Text field is required and cannot be empty.")
        
    try:
        enhanced = await enhance_gist_internal(req.text, req.user_id)
        return EnhanceGistResponse(
            enhanced_gist=enhanced,
            original_text=req.text
        )
    except Exception as exc:
        logger.exception("Gist Enhance Error")
        raise HTTPException(status_code=503, detail=f"Gist enhancement failed: {exc}")
