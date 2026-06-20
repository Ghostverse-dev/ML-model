"""
portraits.py — Character portrait generation via RunPod WAN-2.6 text-to-image.
Exact port of generate_character_portrait() from bedtime-story.py.

Portraits generated via the async flow are automatically saved to S3 at:
  users/{user_id}/bedtime/{character_name}_{uuid}.png
  users/{user_id}/bedtime/{character_name}_{uuid}_meta.json
"""

from __future__ import annotations
import io
import json
import base64
import asyncio
import threading
import traceback
from uuid import uuid4

import httpx
from PIL import Image
import orjson

from story_mode.config import settings
from story_mode.utils import pil_to_b64
from story_mode.exceptions import SafetyViolationError
from story_mode.s3 import (
    build_bedtime_portrait_key,
    build_bedtime_portrait_meta_key,
    upload_bytes_to_s3,
    upload_json_to_s3,
    list_bedtime_portrait_keys,
    delete_file_from_s3,
)


# ── Job registry ──────────────────────────────────────────────────────────────
# Maps job_id -> { user_id, character_name, appearance, nature, art_style_key, saved }
# "saved" flag prevents double-upload if the poll is called multiple times.

_portrait_jobs: dict[str, dict] = {}
_portrait_jobs_lock = threading.Lock()


def _register_job(job_id: str, user_id: str, character_name: str,
                  appearance: str, nature: str, art_style_key: str) -> None:
    with _portrait_jobs_lock:
        _portrait_jobs[job_id] = {
            "user_id":        user_id,
            "character_name": character_name,
            "appearance":     appearance,
            "nature":         nature,
            "art_style_key":  art_style_key,
            "saved":          False,
            "portrait_url":   None,
        }


def _try_save_to_s3(job_id: str, img_bytes: bytes) -> str | None:
    """
    Upload portrait bytes + metadata sidecar to S3.
    Returns the S3 URL on success, None on failure (never raises).
    Idempotent — skips if already saved.
    """
    with _portrait_jobs_lock:
        info = _portrait_jobs.get(job_id)
        if not info or info.get("saved"):
            return info.get("portrait_url") if info else None
        info["saved"] = True

    try:
        portrait_id = uuid4().hex
        user_id         = info["user_id"]
        character_name  = info["character_name"]
        appearance      = info["appearance"]
        nature          = info["nature"]
        art_style_key   = info["art_style_key"]

        import re as _re
        name_part = _re.sub(r"[^A-Za-z0-9._-]+", "_", character_name.strip()).lower()
        try:
            old_keys = [
                k for k in list_bedtime_portrait_keys(user_id)
                if k.split("/")[-1].startswith(f"{name_part}_")
            ]
            for old_key in old_keys:
                try:
                    delete_file_from_s3(old_key)
                    delete_file_from_s3(build_bedtime_portrait_meta_key(old_key))
                except Exception:
                    pass
        except Exception as e:
            print(f"[Portrait/S3] Old portrait cleanup failed: {e}")

        s3_key   = build_bedtime_portrait_key(user_id, character_name, portrait_id)
        meta_key = build_bedtime_portrait_meta_key(s3_key)

        url = upload_bytes_to_s3(img_bytes, s3_key, "image/png")
        upload_json_to_s3(
            {
                "character_name": character_name,
                "appearance":     appearance,
                "nature":         nature,
                "art_style_key":  art_style_key,
            },
            meta_key,
        )

        with _portrait_jobs_lock:
            if job_id in _portrait_jobs:
                _portrait_jobs[job_id]["portrait_url"] = url

        print(f"[Portrait/S3] Saved {character_name!r} for user {user_id!r} → {s3_key}")
        return url

    except Exception as exc:
        print(f"[Portrait/S3] Save failed for job {job_id}: {exc}")
        with _portrait_jobs_lock:
            if job_id in _portrait_jobs:
                _portrait_jobs[job_id]["saved"] = False
        return None


# ── Async LLM Prompt Resolver ───────────────────────────────────────────────

async def _resolve_portrait_prompts(name: str, appearance: str, nature: str) -> tuple[str, str]:
    """
    Classify character as human or creature using LLM to avoid hybrid traits.
    Returns (positive_addition, negative_addition).
    """
    prompt = f"""Character Name: {name}
Appearance: {appearance}
Nature: {nature}

Classify this character. Are they a HUMAN, an ANIMAL/CREATURE, or a FANTASY BEING?
If they are a HUMAN:
Return exactly this JSON: {{"positive": "solo, single character, lifelike realistic face, natural proportions, soft glowing skin, detailed hair, detailed clothing", "negative": "multiple characters, group, crowd"}}

If they are an ANIMAL, CREATURE, or NON-HUMAN:
Return exactly this JSON: {{"positive": "solo, single character, highly detailed animal/creature features, matching species anatomy, vivid textures", "negative": "human face, human skin, human body, person, man, woman, child, humanoid, multiple characters, group, crowd, clothing, clothes"}}

Respond ONLY with valid JSON. No markdown fences."""

    try:
        headers = {
            "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://ghost.app",
        }
        payload = {
            "model": "openai/gpt-4o-mini",
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
            "max_tokens": 150
        }
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(settings.OPENROUTER_URL, headers=headers, json=payload)
        resp.raise_for_status()
        resp_data = orjson.loads(resp.content)
        raw = resp_data["choices"][0]["message"]["content"].strip()
        if "```" in raw:
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        data = orjson.loads(raw.strip())
        return data.get("positive", ""), data.get("negative", "")
    except Exception as e:
        print(f"[_resolve_portrait_prompts] Fallback used. Error: {e}")
        return "solo, single character, lifelike realistic face, natural proportions", "multiple characters"


def _build_portrait_payload(
    name: str,
    appearance: str,
    nature: str,
    pos_add: str,
    neg_add: str,
    art_style_key: str,
) -> dict:
    style_prompt = settings.BEDTIME_ART_STYLES.get(
        art_style_key, settings.BEDTIME_ART_STYLES[settings.BEDTIME_ART_STYLE_DEFAULT]
    )
    is_watercolor = "Watercolor" in art_style_key

    if is_watercolor:
        portrait_prompt = (
            f"masterpiece, best quality, portrait of {name}, "
            f"{appearance}, {nature}, "
            f"{pos_add}, warm friendly expression, "
            "upper body centered, soft warm lighting, "
            f"{style_prompt}, "
            "no text, no watermarks, no borders"
        )
        negative_prompt = (
            f"{neg_add}, cartoon, anime, 3d render, illustration, painting artifact, "
            "ugly, deformed, disfigured, scary, dark, horror, nsfw, "
            "blurry, low quality, pixelated, extra limbs, bad anatomy, "
            "watermark, signature, text, logo, cropped"
        )
    else:
        portrait_prompt = (
            f"masterpiece, best quality, cute adorable kids character portrait of {name}, "
            f"{appearance}, {nature}, "
            f"{pos_add}, big expressive eyes, friendly warm smile, "
            "upper body centered, bright cheerful colors, "
            "plain soft pastel background, high quality, sharp focus, "
            f"{style_prompt}, "
            "no text, no watermarks, no borders"
        )
        negative_prompt = (
            f"{neg_add}, realistic, photorealistic, hyperrealistic, photograph, "
            "ugly, deformed, disfigured, scary, dark, horror, adult, nsfw, "
            "blurry, low quality, pixelated, extra limbs, bad anatomy, "
            "watermark, signature, text, logo, cropped"
        )

    return {
        "input": {
            "prompt": portrait_prompt,
            "negative_prompt": negative_prompt,
            "aspect_ratio": "2:3",
            "width": 512,
            "height": 768,
            "num_inference_steps": 35,
            "guidance_scale": 8.5,
            "enable_safety_checker": False,
        }
    }


def _extract_img_data(output) -> str | bytes | None:
    def _pick(v):
        return v[0] if isinstance(v, list) and v else v

    if isinstance(output, list):
        return _pick(output)
    if isinstance(output, dict):
        return (
            _pick(output.get("images"))
            or _pick(output.get("image"))
            or _pick(output.get("result"))
        )
    if isinstance(output, str):
        return output
    return None


# ── Async blocking portrait generation ───────────────────────────────────────

async def generate_character_portrait(
    name: str,
    appearance: str,
    nature: str,
    art_style_key: str | None = None,
) -> Image.Image | None:
    """
    Generate a character portrait via RunPod WAN-2.6 (async, polls until done).
    Returns a PIL Image on success, None on failure.
    """
    art_style_key = art_style_key or settings.BEDTIME_ART_STYLE_DEFAULT
    pos_add, neg_add = await _resolve_portrait_prompts(name, appearance, nature)
    payload = _build_portrait_payload(name, appearance, nature, pos_add, neg_add, art_style_key)

    headers = {
        "Authorization": f"Bearer {settings.RUNPOD_API_KEY}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(settings.PORTRAIT_URL, headers=headers, json=payload)
        print(f"[Portrait/WAN] HTTP {resp.status_code}")
        resp.raise_for_status()
        data = orjson.loads(resp.content)
        job_id = data.get("id")
        status = data.get("status", "")
        print(f"[Portrait/WAN] Job {job_id} | Status: {status}")

        if status not in ("COMPLETED", "FAILED") and job_id:
            status_url = f"{settings.PORTRAIT_BASE}/status/{job_id}"
            async with httpx.AsyncClient(timeout=30) as poll_client:
                for attempt in range(60):
                    wait = min(2 * (1.5 ** attempt), 8)
                    await asyncio.sleep(wait)
                    sr = await poll_client.get(status_url, headers=headers)
                    sr.raise_for_status()
                    data = orjson.loads(sr.content)
                    status = data.get("status", "")
                    print(f"[Portrait/WAN] Poll {attempt+1}: {status}")
                    if status in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
                        break

        if status in ("FAILED", "CANCELLED", "TIMED_OUT"):
            err_str = str(data.get("error", data)).lower()
            if any(w in err_str for w in ["nsfw", "safety", "flagged", "moderation"]):
                raise SafetyViolationError("Image AI safety filter triggered on portrait.")
            print(f"[Portrait/WAN] Job failed: {data.get('error', data)}")
            return None
        if status != "COMPLETED":
            print(f"[Portrait/WAN] Timed out. Last status: {status}")
            return None

        output = data.get("output")
        print(f"[Portrait/WAN] Output preview: {str(output)[:120]}")
        img_data = _extract_img_data(output)

        if not img_data:
            print(f"[Portrait/WAN] No image in output: {str(output)[:300]}")
            return None

        if isinstance(img_data, str) and img_data.startswith(("http://", "https://")):
            async with httpx.AsyncClient(timeout=60) as dl_client:
                ir = await dl_client.get(img_data)
            ir.raise_for_status()
            return Image.open(io.BytesIO(ir.content)).convert("RGB")

        raw = base64.b64decode(img_data) if isinstance(img_data, str) else img_data
        return Image.open(io.BytesIO(raw)).convert("RGB")

    except Exception as e:
        print(f"[Portrait/WAN] Exception: {e}")
        traceback.print_exc()
        return None


# ── Async portrait submit (fire-and-poll) ─────────────────────────────────────

async def generate_character_portrait_async(
    name: str,
    appearance: str,
    nature: str,
    art_style_key: str | None = None,
    user_id: str = "",
    character_name: str = "",
) -> dict:
    """
    Submit a portrait job to RunPod and return the job_id + initial status
    immediately WITHOUT polling. The caller uses poll_portrait_job() to check progress.

    user_id + character_name are stored in the job registry so the portrait is
    automatically saved to S3 when poll_portrait_job() sees COMPLETED.
    """
    art_style_key = art_style_key or settings.BEDTIME_ART_STYLE_DEFAULT
    pos_add, neg_add = await _resolve_portrait_prompts(name, appearance, nature)
    payload = _build_portrait_payload(name, appearance, nature, pos_add, neg_add, art_style_key)

    headers = {
        "Authorization": f"Bearer {settings.RUNPOD_API_KEY}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(settings.PORTRAIT_URL, headers=headers, json=payload)
    resp.raise_for_status()
    data = orjson.loads(resp.content)
    job_id = data.get("id", "")

    if job_id and user_id and character_name:
        _register_job(
            job_id         = job_id,
            user_id        = user_id,
            character_name = character_name,
            appearance     = appearance,
            nature         = nature,
            art_style_key  = art_style_key,
        )

    return {"job_id": job_id, "status": data.get("status", "IN_QUEUE")}


# ── Poll portrait job ─────────────────────────────────────────────────────────

async def poll_portrait_job(job_id: str) -> dict:
    """
    Poll a RunPod portrait job once.
    Returns {job_id, status, image_b64, portrait_url} where:
    - image_b64 is the base64 JPEG when COMPLETED
    - portrait_url is the S3 URL (set after auto-save, if user_id was provided at submit time)
    """
    headers    = {"Authorization": f"Bearer {settings.RUNPOD_API_KEY}"}
    status_url = f"{settings.PORTRAIT_BASE}/status/{job_id}"

    async with httpx.AsyncClient(timeout=30) as client:
        sr = await client.get(status_url, headers=headers)
    sr.raise_for_status()
    data = orjson.loads(sr.content)
    status = data.get("status", "")

    if status in ("FAILED", "CANCELLED", "TIMED_OUT"):
        err_str = str(data.get("error", data)).lower()
        if any(w in err_str for w in ["nsfw", "safety", "flagged", "moderation"]):
            raise SafetyViolationError("Image AI safety filter triggered on portrait.")

    if status != "COMPLETED":
        return {"job_id": job_id, "status": status, "image_b64": None, "portrait_url": None}

    output = data.get("output")
    img_data = _extract_img_data(output)

    if not img_data:
        return {"job_id": job_id, "status": "COMPLETED_NO_IMAGE", "image_b64": None, "portrait_url": None}

    if isinstance(img_data, str) and img_data.startswith(("http://", "https://")):
        async with httpx.AsyncClient(timeout=60) as dl_client:
            ir = await dl_client.get(img_data)
        ir.raise_for_status()
        img_bytes = ir.content
        pil = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        buf = io.BytesIO()
        pil.save(buf, format="JPEG", quality=92)
        img_bytes = buf.getvalue()
        image_b64 = pil_to_b64(pil)
    else:
        if isinstance(img_data, str) and img_data.startswith("data:image"):
            img_data = img_data.split(",", 1)[1]
        img_bytes = base64.b64decode(img_data) if isinstance(img_data, str) else img_data
        image_b64 = base64.b64encode(img_bytes).decode() if isinstance(img_bytes, bytes) else img_data

    portrait_url = _try_save_to_s3(job_id, img_bytes)

    return {
        "job_id":       job_id,
        "status":       "COMPLETED",
        "image_b64":    image_b64,
        "portrait_url": portrait_url,
    }
