"""
story_mode/routers.py — Quick Mode & Bedtime Mode routers.
Extracted from Story_mode/main.py — adapted to use story_mode.* imports.
"""

from __future__ import annotations
import uuid
import asyncio
import threading
import traceback

from fastapi import APIRouter, HTTPException, BackgroundTasks, Query

from story_mode.config import (
    settings,
    # Quick Mode static data pulled from settings
)
from story_mode.models import (
    # Quick Mode
    QuickQ2ChipsRequest, QuickQ4ChipsRequest, QuickQ5ChipsRequest,
    QuickQ6ChipsRequest, QuickQ7ChipsRequest, QuickQ8ChipsRequest,
    ChipsResponse,
    QuickChipsBatchRequest, QuickChipsBatchResponse,
    QuickStoryContextRequest, QuickStoryContextResponse,
    QuickGenerateS3Request, QuickCoverS3Request,
    # Bedtime Mode
    BedtimePortraitRequest, BedtimePortraitJobResponse, BedtimePortraitStatusResponse,
    BedtimeCharacterRef, BedtimeGenerateS3Request,
    BedtimeCoverRequest,
    # Cover/Back
    CoverBackResponse,
    # Shared
    GenerateStartResponse, GenerateStatusResponse,
    AudiencePresetInfo, VoiceModeInfo, ArtStyleItem, OccasionItem,
    # Title
    QuickTitleRequest, QuickTitleResponse,
    BedtimeTitleRequest, BedtimeTitleResponse,
)
from story_mode.sm_characters import router as sm_characters_router
from story_mode.s3 import (
    list_character_keys,
    list_bedtime_portrait_keys,
    download_file_to_bytes,
    download_json_from_s3,
    parse_character_key,
    build_character_meta_key,
    build_bedtime_portrait_meta_key,
    build_user_bedtime_prefix,
    build_image_url,
    delete_file_from_s3,
)
from story_mode.cover_back import (
    generate_cover_and_back,
    generate_title_options,
    generate_bedtime_title_options,
)
from story_mode.chips import (
    gen_q1_chips, gen_q2_chips, gen_q4_chips, gen_q5_chips,
    gen_q6_chips, gen_q7_chips, gen_q8_chips,
)
from story_mode.portraits import (
    generate_character_portrait_async,
    generate_character_portrait,
    poll_portrait_job,
)
from story_mode.story import build_story_context
from story_mode.pipeline import run_quick_pipeline, run_bedtime_pipeline
from story_mode.exceptions import SafetyViolationError
from utils.moderation import check_text_safety, check_multiple_texts

import logging
logger = logging.getLogger("story_api")

# ── In-memory task store shared between quick + bedtime ──────────────────────
_tasks: dict[str, dict] = {}
_tasks_lock = threading.Lock()


# ═══════════════════════════════════════════════════════════════════════════════
#  QUICK MODE ROUTER  —  /quick
# ═══════════════════════════════════════════════════════════════════════════════

quick = APIRouter(prefix="/quick", tags=["📖 Quick Mode"])


@quick.get("/info")
def quick_info():
    return {
        "mode":        "Quick Mode",
        "description": "Personalized emotional storybook as a gift for someone you love.",
        "story_model": "GPT-4o-mini (OpenRouter)",
        "steps": {
            "0": "Occasion fast-path (optional) — GET /quick/occasions",
            "1": "Who is this for? — GET /quick/who-choices",
            "2": "Why are you making it? — POST /quick/chips/q2-reason",
            "3": "Who will read it? — GET /quick/audience-presets",
            "4": "Emotional tone — POST /quick/chips/q4-tone",
            "5": "Real-life setting — POST /quick/chips/q5-setting",
            "6": "3 personality quirks — POST /quick/chips/q6-quirks",
            "7": "Inner journey — POST /quick/chips/q7-journey",
            "8": "How it ends — POST /quick/chips/q8-ending",
            "9": "Illustration style — GET /quick/art-styles",
            "10": "Upload real character photo(s) via POST /sm-characters/upload",
            "11": "Collect identity + mapping — ask recipient_name, author_name, author_relationship and map uploaded characters to Recipient / Author / supporting roles",
            "12": "Occasion date — if GET /quick/occasions says date_bound=true, ask the original date using date_label and pass it as occasion_date",
        },
        "identity_requirements": {
            "always_ask": ["recipient_name", "author_name", "author_relationship"],
            "character_mapping": "At least one uploaded character must resolve to Recipient. Multiple Recipients are allowed. If author_in_story=true, one uploaded character must resolve to Author.",
            "date_rule": "When an occasion item has date_bound=true, collect occasion_date before story-context/generate.",
        },
        "generate": "POST /quick/generate-s3  →  GET /quick/generate/status/{task_id}",
    }


@quick.get("/occasions")
def quick_occasions():
    """All active occasions with their fast-path auto-fill values."""
    from utils.date_utils import get_active_occasion_catalog
    date_bound_map = settings.DATE_BOUND_OCCASIONS
    items = []
    for item in get_active_occasion_catalog():
        meta = date_bound_map.get(item["occasion"])
        item["date_bound"] = bool(meta)
        item["date_label"] = meta["date_label"] if meta else None
        item["required_fields"] = [
            "recipient_name",
            "author_name",
            "author_relationship",
            *(["occasion_date"] if meta else []),
        ]
        items.append(OccasionItem(**item).model_dump())
    return {"occasions": items}


@quick.get("/who-choices")
async def quick_who_choices(occasion: str = ""):
    try:
        chips = await gen_q1_chips(occasion)
    except Exception:
        logger.exception("who-choices chip generation failed")
        raise HTTPException(status_code=503, detail="Chip generation temporarily unavailable. Please try again.")
    return {"choices": chips}


@quick.get("/audience-presets")
def quick_audience_presets():
    presets = [
        AudiencePresetInfo(
            key           = k,
            pages         = v["pages"],
            tone_guidance = v["tone_guidance"],
            pacing        = v["pacing"],
            language      = v["language"],
            story_shape   = v["story_shape"],
            default_style = v["default_style"],
        )
        for k, v in settings.AUDIENCE_PRESETS.items()
    ]
    return {"presets": [p.model_dump() for p in presets]}


@quick.get("/art-styles")
def quick_art_styles():
    return {"art_styles": sorted(settings.ART_STYLE_CHOICES)}


@quick.get("/voice-modes")
def quick_voice_modes():
    modes = [
        VoiceModeInfo(
            key     = k,
            desc    = v["desc"],
            example = v["example"],
            use_for = v["use_for"],
        )
        for k, v in settings.VOICE_MODES.items()
    ]
    return {"modes": [m.model_dump() for m in modes], "default": settings.VOICE_MODE_DEFAULT}




@quick.get("/auto-audience")
def quick_auto_audience(q1: str):
    from story_mode.config import auto_audience_for_q1
    return {"q1": q1, "recommended_audience": auto_audience_for_q1(q1)}


@quick.get("/auto-voice-mode")
def quick_auto_voice_mode(q1: str):
    from story_mode.config import auto_voice_mode_for_q1
    return {"q1": q1, "recommended_voice_mode": auto_voice_mode_for_q1(q1)}


# ── Dynamic Chip Endpoints ─────────────────────────────────────────────────────

@quick.post("/chips/q2-reason", response_model=ChipsResponse)
async def quick_chips_q2(req: QuickQ2ChipsRequest):
    await check_text_safety(req.q1)
    try:
        chips = await gen_q2_chips(req.q1, req.audience, req.occasion)
        source = "ai" if chips != settings.Q2_FALLBACK else "fallback"
    except Exception:
        logger.exception("q2 chip generation failed, returning fallback")
        chips, source = settings.Q2_FALLBACK, "fallback"
    return ChipsResponse(chips=chips, source=source)


@quick.post("/chips/q4-tone", response_model=ChipsResponse)
async def quick_chips_q4(req: QuickQ4ChipsRequest):
    await check_multiple_texts([req.q1, req.q2])
    try:
        chips = await gen_q4_chips(req.q1, req.q2, req.audience, req.occasion)
        source = "ai" if chips != settings.Q4_FALLBACK else "fallback"
    except Exception:
        logger.exception("q4 chip generation failed, returning fallback")
        chips, source = settings.Q4_FALLBACK, "fallback"
    return ChipsResponse(chips=chips, source=source)


@quick.post("/chips/q5-setting", response_model=ChipsResponse)
async def quick_chips_q5(req: QuickQ5ChipsRequest):
    await check_multiple_texts([req.q1, req.q2, req.q4])
    try:
        chips = await gen_q5_chips(req.q1, req.q2, req.q4, req.occasion, req.audience)
        source = "ai" if chips != settings.Q5_FALLBACK else "fallback"
    except Exception:
        logger.exception("q5 chip generation failed, returning fallback")
        chips, source = settings.Q5_FALLBACK, "fallback"
    return ChipsResponse(chips=chips, source=source)


@quick.post("/chips/q6-quirks", response_model=ChipsResponse)
async def quick_chips_q6(req: QuickQ6ChipsRequest):
    await check_multiple_texts([req.q1, req.q2, req.q4, req.q5])
    try:
        chips = await gen_q6_chips(req.q1, req.q2, req.q4, req.q5, req.audience, req.occasion)
        source = "ai" if chips != settings.Q6_FALLBACK else "fallback"
    except Exception:
        logger.exception("q6 chip generation failed, returning fallback")
        chips, source = settings.Q6_FALLBACK, "fallback"
    return ChipsResponse(chips=chips, source=source)


@quick.post("/chips/q7-journey", response_model=ChipsResponse)
async def quick_chips_q7(req: QuickQ7ChipsRequest):
    await check_multiple_texts([req.q1, req.q2, req.q4, req.q5])
    try:
        chips = await gen_q7_chips(req.q1, req.q2, req.q4, req.q5, req.audience, req.occasion)
        source = "ai" if chips != settings.Q7_FALLBACK else "fallback"
    except Exception:
        logger.exception("q7 chip generation failed, returning fallback")
        chips, source = settings.Q7_FALLBACK, "fallback"
    return ChipsResponse(chips=chips, source=source)


@quick.post("/chips/q8-ending", response_model=ChipsResponse)
async def quick_chips_q8(req: QuickQ8ChipsRequest):
    await check_multiple_texts([req.q1, req.q2, req.q4, req.q5, req.q7])
    try:
        chips = await gen_q8_chips(req.q1, req.q2, req.q4, req.q5, req.q7, req.audience, req.occasion)
        source = "ai" if chips != settings.Q8_FALLBACK else "fallback"
    except Exception:
        logger.exception("q8 chip generation failed, returning fallback")
        chips, source = settings.Q8_FALLBACK, "fallback"
    return ChipsResponse(chips=chips, source=source)


@quick.post("/chips/batch", response_model=QuickChipsBatchResponse,
            summary="Generate multiple chip steps in a single parallel round-trip")
async def quick_chips_batch(req: QuickChipsBatchRequest):
    """
    Run any combination of chip steps Q2-Q8 in parallel.
    Pass the maximum context you have; steps that lack required inputs are skipped.
    """
    await check_multiple_texts([req.q1, req.q2, req.q4, req.q5, req.q7])

    steps = set(req.steps) & {2, 4, 5, 6, 7, 8}

    # Build coroutines for the requested steps (skip steps with missing required context)
    coros: dict[int, object] = {}
    if 2 in steps:
        coros[2] = gen_q2_chips(req.q1, req.audience, req.occasion)
    if 4 in steps and req.q2:
        coros[4] = gen_q4_chips(req.q1, req.q2, req.audience, req.occasion)
    if 5 in steps and req.q2 and req.q4:
        coros[5] = gen_q5_chips(req.q1, req.q2, req.q4, req.occasion, req.audience)
    if 6 in steps and req.q2 and req.q4:
        coros[6] = gen_q6_chips(req.q1, req.q2, req.q4, req.q5, req.audience, req.occasion)
    if 7 in steps and req.q2 and req.q4 and req.q5:
        coros[7] = gen_q7_chips(req.q1, req.q2, req.q4, req.q5, req.audience, req.occasion)
    if 8 in steps and req.q2 and req.q4 and req.q5 and req.q7:
        coros[8] = gen_q8_chips(req.q1, req.q2, req.q4, req.q5, req.q7, req.audience, req.occasion)

    if not coros:
        return QuickChipsBatchResponse()

    step_keys = list(coros.keys())
    results = await asyncio.gather(*coros.values(), return_exceptions=True)

    out: dict[str, list[str] | None] = {}
    for step, result in zip(step_keys, results):
        out[f"q{step}"] = result if not isinstance(result, Exception) else None

    return QuickChipsBatchResponse(**out)


# ── Story Context ──────────────────────────────────────────────────────────────

@quick.post("/story-context", response_model=QuickStoryContextResponse)
async def quick_story_context(req: QuickStoryContextRequest):
    await check_multiple_texts([req.q1, req.q2, req.q4_tone, req.q5_setting, req.q6_quirks, req.q7_journey, req.q8_ending, req.story_prompt, req.recipient_name, req.author_name, req.author_relationship])
    try:
        from story_mode.pipeline import _build_milestone_text
        milestone_text, _ = _build_milestone_text(req.occasion, req.occasion_date)
        ctx = build_story_context(
            q1=req.q1, q2=req.q2, q3_audience=req.q3_audience,
            q4_tone=req.q4_tone, q5_setting=req.q5_setting,
            q6_quirks=req.q6_quirks, q7_journey=req.q7_journey,
            q8_ending=req.q8_ending, art_style=req.art_style,
            story_prompt=req.story_prompt,
            recipient_name=req.recipient_name,
            author_name=req.author_name,
            author_relationship=req.author_relationship,
            milestone_text=milestone_text,
        )
    except Exception:
        logger.exception("story-context build failed")
        raise HTTPException(status_code=503, detail="Story context generation failed. Please try again.")
    return QuickStoryContextResponse(story_context=ctx)


# ── Generate (S3 flow) ─────────────────────────────────────────────────────────

@quick.get("/generate/status/{task_id}", response_model=GenerateStatusResponse)
def quick_generate_status(task_id: str):
    with _tasks_lock:
        task = _tasks.get(task_id)
    if not task or task.get("mode") != "quick":
        raise HTTPException(status_code=404, detail=f"Quick Mode task '{task_id}' not found.")
    return GenerateStatusResponse(
        task_id    = task_id,
        mode       = "quick",
        status     = task["status"],
        progress   = task["progress"],
        total_pages= task.get("total_pages", 0),
        pages_b64  = task.get("pages_b64", []),
        error      = task.get("error"),
    )


def _fetch_characters_from_s3(user_id: str, char_refs: list) -> list[dict]:
    import base64, re

    all_keys = list_character_keys(user_id)

    def _normalize(name: str) -> str:
        return re.sub(r"[^a-z0-9._-]+", "_", name.strip().lower())

    chars_input: list[dict] = []
    missing: list[str] = []

    for ref in char_refs:
        name      = (ref.name or "").strip()
        norm_name = _normalize(name)

        matched = sorted([
            k for k in all_keys
            if k.split("/")[-1].startswith(norm_name + "_")
        ])

        if not matched:
            missing.append(name)
            continue

        best_key = matched[-1]

        mk = build_character_meta_key(best_key)
        try:
            best_meta = download_json_from_s3(mk) or {}
        except Exception:
            best_meta = {}

        img_bytes = download_file_to_bytes(best_key)
        image_b64 = base64.b64encode(img_bytes).decode()

        desc = best_meta.get("desc") or ""

        chars_input.append({
            "name":      name,
            "desc":      desc,
            "image_b64": image_b64,
            "relation":  (getattr(ref, "relation", "") or "").strip(),
        })

    if missing:
        raise ValueError(
            f"No uploaded photo found in S3 for character(s): {', '.join(missing)}. "
            f"Upload them first via POST /sm-characters/upload with user_id={user_id!r}."
        )

    return chars_input


async def _run_quick_s3_task(task_id: str, req: QuickGenerateS3Request):
    def _progress(frac: float, msg: str):
        with _tasks_lock:
            _tasks[task_id]["progress"] = frac

    with _tasks_lock:
        _tasks[task_id]["status"] = "running"

    try:
        chars_input = _fetch_characters_from_s3(req.user_id, req.characters)
        pages_b64 = await run_quick_pipeline(
            occasion          = req.occasion,
            q1                = req.q1,
            q2                = req.q2,
            q3_audience       = req.q3_audience,
            q4_tone           = req.q4_tone,
            q5_setting        = req.q5_setting,
            q6_quirks         = req.q6_quirks,
            q7_journey        = req.q7_journey,
            q8_ending         = req.q8_ending,
            art_style         = req.art_style,
            voice_mode        = req.voice_mode or settings.VOICE_MODE_DEFAULT,
            story_prompt      = req.story_prompt or "",
            recipient_name    = req.recipient_name or "",
            author_name       = req.author_name or "",
            author_relationship = req.author_relationship or "",
            author_in_story   = req.author_in_story,
            occasion_date     = req.occasion_date or "",
            characters_input  = chars_input,
            num_pages         = req.num_pages,
            progress_callback = _progress,
        )
        with _tasks_lock:
            _tasks[task_id].update(
                status="completed", progress=1.0,
                pages_b64=pages_b64, total_pages=len(pages_b64),
            )
    except SafetyViolationError as e:
        with _tasks_lock:
            _tasks[task_id].update(
                status="failed",
                error="SAFETY_FLAG: Your prompt or story was flagged by safety filters. Please adjust sensitive terms (e.g., 'giving a bath') and try again."
            )
    except Exception as e:
        traceback.print_exc()
        with _tasks_lock:
            _tasks[task_id].update(status="failed", error=str(e))


@quick.post("/generate-s3", response_model=GenerateStartResponse,
            summary="Start Quick Mode generation using S3-stored character photos")
async def quick_generate_s3(req: QuickGenerateS3Request, background_tasks: BackgroundTasks):
    await check_multiple_texts([
        req.q1, req.q2, req.q4_tone, req.q5_setting, req.q6_quirks,
        req.q7_journey, req.q8_ending, req.story_prompt,
        req.recipient_name, req.author_name, req.author_relationship, *req.relations.values(),
    ])
    task_id = str(uuid.uuid4())
    with _tasks_lock:
        _tasks[task_id] = {
            "status": "pending", "mode": "quick", "progress": 0.0,
            "total_pages": 0, "pages_b64": [], "error": None,
        }
    background_tasks.add_task(_run_quick_s3_task, task_id, req)
    return GenerateStartResponse(
        task_id=task_id, mode="quick",
        message="Quick Mode (S3) generation started. Poll /quick/generate/status/{task_id}",
    )


@quick.post("/title", response_model=QuickTitleResponse)
async def quick_title(req: QuickTitleRequest):
    await check_text_safety(req.story_context)
    try:
        titles = await generate_title_options(req.story_context)
    except Exception:
        logger.exception("quick title generation failed")
        raise HTTPException(status_code=503, detail="Title generation failed. Please try again.")
    return QuickTitleResponse(titles=titles)


@quick.post("/cover-s3", response_model=CoverBackResponse,
            summary="Generate cover + back cover using S3-stored character photos")
async def quick_cover_s3(req: QuickCoverS3Request):
    await check_multiple_texts([req.story_context, req.story_title, req.q1, req.occasion, req.recipient_name, req.author_name, req.author_relationship])
    if not req.characters:
        raise HTTPException(status_code=422, detail="At least 1 character is required.")
    if not req.story_context.strip():
        raise HTTPException(status_code=422, detail="story_context is required.")

    try:
        chars_input = _fetch_characters_from_s3(req.user_id, req.characters)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    from story_mode.cover_back import build_dedication_line
    dedication = build_dedication_line(
        recipient_name      = req.recipient_name or (chars_input[0]["name"] if chars_input else ""),
        occasion_date       = req.occasion_date,
        author_name         = req.author_name,
        author_relationship = req.author_relationship,
    ) if (req.author_name or req.author_relationship or req.occasion_date) else ""

    style_prompt = settings.ART_STYLE_LABEL_MAP.get(req.art_style, req.art_style)
    try:
        result = await generate_cover_and_back(
            pages_text       = [req.story_context],
            char_names       = [c["name"] for c in chars_input],
            char_descs       = [c["desc"]  for c in chars_input],
            char_b64s        = [c["image_b64"] for c in chars_input],
            art_style_prompt = style_prompt,
            mode             = "quick",
            story_title      = req.story_title or "",
            occasion         = req.occasion or "",
            q1               = req.q1 or "",
            qr_url           = req.qr_url or None,
            dedication       = dedication,
        )
    except HTTPException:
        raise
    except SafetyViolationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        logger.exception("quick cover generation failed")
        raise HTTPException(status_code=503, detail="Cover generation failed. Please try again.")
    return CoverBackResponse(
        title        = result["title"],
        back_blurb   = result["back_blurb"],
        cover_b64    = result.get("cover_b64"),
        back_b64     = result.get("back_b64"),
        cover_prompt = result.get("cover_prompt", ""),
        back_prompt  = result.get("back_prompt", ""),
        dedication   = result.get("dedication", ""),
        error        = result.get("error"),
    )


# ═══════════════════════════════════════════════════════════════════════════════
#  BEDTIME MODE ROUTER  —  /bedtime
# ═══════════════════════════════════════════════════════════════════════════════

bedtime = APIRouter(prefix="/bedtime", tags=["🌙 Bedtime Mode"])


@bedtime.get("/info")
def bedtime_info():
    return {
        "mode":        "Bedtime Mode",
        "description": "A magical kids bedtime adventure with custom AI-generated characters.",
        "story_model": "Gemini 3.5 Flash multimodal",
        "pages":       8,
        "steps": {
            "1": "Create characters — POST /bedtime/portrait/generate → poll GET /bedtime/portrait/status/{job_id}",
            "2": "Write your story idea",
            "3": "Pick art style — GET /bedtime/art-styles",
            "4": "Generate — POST /bedtime/generate-s3 → poll GET /bedtime/generate/status/{task_id}",
        },
    }


@bedtime.get("/art-styles")
def bedtime_art_styles():
    return {
        "art_styles": sorted(settings.BEDTIME_ART_STYLES.keys()),
        "default": settings.BEDTIME_ART_STYLE_DEFAULT,
    }


@bedtime.post("/portrait/generate", response_model=BedtimePortraitJobResponse)
async def bedtime_portrait_generate(req: BedtimePortraitRequest):
    await check_multiple_texts([req.character_name, req.appearance, req.nature])
    if not req.character_name.strip():
        raise HTTPException(status_code=422, detail="character_name is required.")
    if not req.user_id.strip():
        raise HTTPException(status_code=422, detail="user_id is required.")
    try:
        result = await generate_character_portrait_async(
            name           = req.character_name.strip(),
            appearance     = req.appearance or "",
            nature         = req.nature or "",
            art_style_key  = req.art_style_key or settings.BEDTIME_ART_STYLE_DEFAULT,
            user_id        = req.user_id.strip(),
            character_name = req.character_name.strip(),
        )
    except SafetyViolationError:
        raise HTTPException(
            status_code=400,
            detail="SAFETY_FLAG: Your prompt was flagged by safety filters. Please adjust the content and try again."
        )
    except Exception:
        logger.exception("portrait generation failed")
        raise HTTPException(status_code=503, detail="Portrait generation failed. Please try again.")
    return BedtimePortraitJobResponse(
        job_id       = result["job_id"],
        status       = result["status"],
        image_b64    = None,
        portrait_url = None,
    )


@bedtime.get("/portrait/status/{job_id}", response_model=BedtimePortraitStatusResponse)
async def bedtime_portrait_status(job_id: str):
    try:
        result = await poll_portrait_job(job_id)
    except SafetyViolationError as e:
        raise HTTPException(
            status_code=400,
            detail="SAFETY_FLAG: Your prompt was flagged by safety filters. Please adjust sensitive terms and try again."
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    return BedtimePortraitStatusResponse(
        job_id       = result["job_id"],
        status       = result["status"],
        image_b64    = result.get("image_b64"),
        portrait_url = result.get("portrait_url"),
    )


@bedtime.get("/portrait/list")
def bedtime_portrait_list(user_id: str):
    user_id = user_id.strip()
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")

    try:
        keys = list_bedtime_portrait_keys(user_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    portraits = []
    for key in sorted(keys):
        filename = key.split("/")[-1]
        base     = filename[:-4]
        name, _, pid = base.rpartition("_")

        meta_key = build_bedtime_portrait_meta_key(key)
        try:
            meta = download_json_from_s3(meta_key) or {}
        except Exception:
            meta = {}

        portraits.append({
            "character_name": meta.get("character_name") or name,
            "portrait_id":    pid,
            "key":            key,
            "image_url":      build_image_url(key),
            "appearance":     meta.get("appearance", ""),
            "nature":         meta.get("nature", ""),
            "art_style_key":  meta.get("art_style_key", ""),
        })

    return {"user_id": user_id, "portraits": portraits}


@bedtime.delete(
    "/portrait/delete",
    summary="Delete a bedtime portrait and its metadata from S3",
    description="""
Delete a saved AI portrait and its metadata sidecar by `portrait_id`.

The `portrait_id` is the UUID shown in `GET /bedtime/portrait/list`.
Both the portrait image and its `_meta.json` sidecar are removed.
""",
)
async def bedtime_portrait_delete(
    user_id:     str = Query(..., description="Your unique user ID"),
    portrait_id: str = Query(..., description="Portrait ID from GET /bedtime/portrait/list"),
):
    import asyncio

    user_id     = user_id.strip()
    portrait_id = portrait_id.strip()

    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required")
    if not portrait_id:
        raise HTTPException(status_code=400, detail="portrait_id is required")

    # ── Resolve portrait_id → S3 key ─────────────────────────────────────────
    try:
        all_keys = await asyncio.get_event_loop().run_in_executor(
            None, list_bedtime_portrait_keys, user_id
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    # Key format: users/{user_id}/bedtime/{name}_{portrait_id}.png
    matched = [
        k for k in all_keys
        if k.split("/")[-1].endswith(f"_{portrait_id}.png")
    ]

    if not matched:
        raise HTTPException(
            status_code=404,
            detail=f"No portrait found for portrait_id={portrait_id!r}. "
                   f"Check available portraits via GET /bedtime/portrait/list?user_id={user_id}",
        )

    portrait_key = matched[0]

    # Security: verify the key belongs to this user
    expected_prefix = build_user_bedtime_prefix(user_id)
    if not portrait_key.startswith(expected_prefix):
        raise HTTPException(status_code=403, detail="portrait_id does not belong to this user_id")

    # ── Delete portrait image ─────────────────────────────────────────────────
    try:
        await asyncio.get_event_loop().run_in_executor(None, delete_file_from_s3, portrait_key)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    # ── Delete metadata sidecar (non-fatal if missing) ────────────────────────
    meta_key = build_bedtime_portrait_meta_key(portrait_key)
    try:
        await asyncio.get_event_loop().run_in_executor(None, delete_file_from_s3, meta_key)
    except Exception:
        pass  # sidecar deletion failure is non-fatal

    return {
        "message":     "Portrait deleted successfully",
        "portrait_id": portrait_id,
        "key":         portrait_key,
    }


def _fetch_bedtime_portraits_by_ids(user_id: str, portrait_ids: list[str]) -> list[dict]:
    """
    Fetch bedtime character portraits from S3 by their portrait_ids.

    portrait_id is the UUID segment in the S3 key filename:
      users/{user_id}/bedtime/{name}_{portrait_id}.png

    Returns a list of dicts with: name, appearance, nature, image_b64.
    Raises ValueError if any portrait_id is not found.
    """
    import base64 as _b64

    all_keys = list_bedtime_portrait_keys(user_id)

    # Build a fast lookup: portrait_id -> s3_key
    # Key format: users/{uid}/bedtime/{name}_{portrait_id}.png
    id_to_key: dict[str, str] = {}
    for key in all_keys:
        filename = key.split("/")[-1]          # e.g. "akmal_abc123.png"
        if filename.endswith(".png"):
            base = filename[:-4]               # "akmal_abc123"
            _, _, pid = base.rpartition("_")   # pid = "abc123"
            if pid:
                id_to_key[pid] = key

    chars_input: list[dict] = []
    missing: list[str] = []

    for pid in portrait_ids[:3]:              # max 3 characters
        pid = pid.strip()
        key = id_to_key.get(pid)

        if not key:
            missing.append(pid)
            continue

        img_bytes = download_file_to_bytes(key)
        image_b64 = _b64.b64encode(img_bytes).decode()

        meta_key = build_bedtime_portrait_meta_key(key)
        try:
            meta = download_json_from_s3(meta_key) or {}
        except Exception:
            meta = {}

        chars_input.append({
            "name":       meta.get("character_name") or key.split("/")[-1].rsplit("_", 1)[0],
            "appearance": meta.get("appearance", ""),
            "nature":     meta.get("nature", ""),
            "image_b64":  image_b64,
        })
        print(f"[BedtimeFetch] Loaded portrait {pid!r} → {meta.get('character_name', '?')}")

    if missing:
        raise ValueError(
            f"No portrait found in S3 for portrait_id(s): {', '.join(missing)}. "
            f"Check the IDs via GET /bedtime/portrait/list?user_id={user_id!r}."
        )

    return chars_input


async def _run_bedtime_s3_task(task_id: str, req: BedtimeGenerateS3Request):
    def _progress(frac: float, msg: str):
        with _tasks_lock:
            _tasks[task_id]["progress"] = frac

    with _tasks_lock:
        _tasks[task_id]["status"] = "running"

    try:
        chars_input = _fetch_bedtime_portraits_by_ids(req.user_id, req.portrait_ids)
        pages_b64 = await run_bedtime_pipeline(
            characters_input  = chars_input,
            story_prompt      = req.story_prompt or "",
            bedtime_art_style = req.bedtime_art_style or settings.BEDTIME_ART_STYLE_DEFAULT,
            num_pages         = req.num_pages,
            progress_callback = _progress,
        )
        with _tasks_lock:
            _tasks[task_id].update(
                status="completed", progress=1.0,
                pages_b64=pages_b64, total_pages=len(pages_b64),
            )
    except SafetyViolationError as e:
        with _tasks_lock:
            _tasks[task_id].update(
                status="failed",
                error="SAFETY_FLAG: Your prompt or story was flagged by safety filters. Please adjust sensitive terms (e.g., 'giving a bath') and try again."
            )
    except Exception as e:
        traceback.print_exc()
        with _tasks_lock:
            _tasks[task_id].update(status="failed", error=str(e))


@bedtime.post("/generate-s3", response_model=GenerateStartResponse,
              summary="Start Bedtime Mode generation using S3-stored portraits")
async def bedtime_generate_s3(req: BedtimeGenerateS3Request, background_tasks: BackgroundTasks):
    await check_text_safety(req.story_prompt)
    task_id = str(uuid.uuid4())
    with _tasks_lock:
        _tasks[task_id] = {
            "status": "pending", "mode": "bedtime", "progress": 0.0,
            "total_pages": 0, "pages_b64": [], "error": None,
        }
    background_tasks.add_task(_run_bedtime_s3_task, task_id, req)
    return GenerateStartResponse(
        task_id=task_id, mode="bedtime",
        message="Bedtime Mode (S3) generation started. Poll /bedtime/generate/status/{task_id}",
    )


@bedtime.get("/generate/status/{task_id}", response_model=GenerateStatusResponse)
def bedtime_generate_status(task_id: str):
    with _tasks_lock:
        task = _tasks.get(task_id)
    if not task or task.get("mode") != "bedtime":
        raise HTTPException(status_code=404, detail=f"Bedtime Mode task '{task_id}' not found.")
    return GenerateStatusResponse(
        task_id    = task_id,
        mode       = "bedtime",
        status     = task["status"],
        progress   = task["progress"],
        total_pages= task.get("total_pages", 0),
        pages_b64  = task.get("pages_b64", []),
        error      = task.get("error"),
    )


@bedtime.post("/title", response_model=BedtimeTitleResponse)
async def bedtime_title(req: BedtimeTitleRequest):
    await check_text_safety(req.story_prompt)
    try:
        titles = await generate_bedtime_title_options(req.story_prompt)
    except Exception:
        logger.exception("bedtime title generation failed")
        raise HTTPException(status_code=503, detail="Title generation failed. Please try again.")
    return BedtimeTitleResponse(titles=titles)


@bedtime.post("/cover", response_model=CoverBackResponse)
async def bedtime_cover(req: BedtimeCoverRequest):
    await check_multiple_texts([req.story_prompt, req.story_title])
    if not req.portrait_ids:
        raise HTTPException(status_code=422, detail="At least 1 portrait_id is required.")
    if not req.story_prompt.strip():
        raise HTTPException(status_code=422, detail="story_prompt is required.")

    try:
        chars_input = _fetch_bedtime_portraits_by_ids(req.user_id, req.portrait_ids)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    style_prompt = settings.BEDTIME_ART_STYLES.get(
        req.bedtime_art_style or settings.BEDTIME_ART_STYLE_DEFAULT,
        settings.BEDTIME_ART_STYLES[settings.BEDTIME_ART_STYLE_DEFAULT]
    )
    try:
        result = await generate_cover_and_back(
            pages_text       = [req.story_prompt],
            char_names       = [c["name"] for c in chars_input],
            char_descs       = [c["appearance"] for c in chars_input],
            char_b64s        = [c["image_b64"] for c in chars_input],
            art_style_prompt = style_prompt,
            mode             = "bedtime",
            story_title      = req.story_title or "",
            qr_url           = req.qr_url or None,
        )
    except HTTPException:
        raise
    except SafetyViolationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        logger.exception("bedtime cover generation failed")
        raise HTTPException(status_code=503, detail="Cover generation failed. Please try again.")
    return CoverBackResponse(
        title        = result["title"],
        back_blurb   = result["back_blurb"],
        cover_b64    = result.get("cover_b64"),
        back_b64     = result.get("back_b64"),
        cover_prompt = result.get("cover_prompt", ""),
        back_prompt  = result.get("back_prompt", ""),
        error        = result.get("error"),
    )
