"""
cover_back.py — Cover page and back cover generation for Ghost Story Mode API.

Ported from E:/nano/images/cover_back.py.
Adapted to use:
  - OpenRouter (GPT-4o-mini) instead of MongoDB-backed LLM calls
  - RunPod endpoint (same as page images) for image generation
  - In-memory base64 character photos instead of S3 keys
  - PIL (Pillow) for back-cover branding overlay
  - No QR code dependency (optional, skipped if qrcode not installed)

Two separate flows:
  - Quick Mode:  characters are real uploaded photos
  - Bedtime Mode: characters are AI-generated portraits
"""

from __future__ import annotations
import io
import re
import asyncio
import base64
import textwrap
import traceback
from typing import Optional

import httpx
from PIL import Image, ImageDraw, ImageFont
import orjson

from story_mode.config import settings
from story_mode.utils import pil_to_b64

# ─────────────────────────────────────────────────────────────────────────────
# BRANDING CONSTANTS
# ─────────────────────────────────────────────────────────────────────────────

import os as _os

# Absolute path to the bundled Ghost logo (circle PNG with transparency)
_HERE = _os.path.abspath(_os.path.dirname(__file__))
_PUBLIC_DIR   = _os.path.join(_HERE, "..", "public")   # ALL/public/ (one level up from story_mode/)
_FONTS_DIR    = _os.path.join(_PUBLIC_DIR, "fonts")
BRAND_LOGO_PATH = _os.path.abspath(_os.path.join(_PUBLIC_DIR, "cropped_circle_image (1).png"))

# Brand copy
BRAND_TAGLINE_TEXT   = "Crafted on Ghostverse.ai"
BRAND_TAGLINE_BG     = (80, 0, 100, 180)   # RGBA purple pill

# Layout ratios (mirror nano's runtime_config defaults)
BRAND_LOGO_SIZE_RATIO = 0.11    # logo = 11% of min(w, h)
QR_SIZE_RATIO         = 0.14    # QR   = 14% of min(w, h)
QR_MARGIN_RATIO       = 0.03
DEFAULT_QR_URL        = "https://talescraftco.com/"

# Font preset candidates (bundled → system fallbacks)
_FONT_PRESETS = {
    "playful":      ["Nunito-VariableFont_wght.ttf", "Quicksand-VariableFont_wght.ttf"],
    "modern_sans":  ["Quicksand-VariableFont_wght.ttf", "Nunito-VariableFont_wght.ttf"],
}


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS — LLM
# ─────────────────────────────────────────────────────────────────────────────

async def _llm(system: str, user: str, temp: float = 0.5) -> str:
    """Thin async wrapper around OpenRouter (GPT-4o-mini)."""
    headers = {
        "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://ghost.app",
        "X-Title": "Ghost Cover Engine",
    }
    payload = {
        "model": "openai/gpt-4o-mini",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        "temperature": temp,
        "max_tokens": 600,
    }
    async with httpx.AsyncClient(timeout=40) as client:
        resp = await client.post(settings.OPENROUTER_URL, headers=headers, json=payload)
    resp.raise_for_status()
    resp_data = orjson.loads(resp.content)
    return (resp_data["choices"][0]["message"]["content"] or "").strip()


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS — RunPod image generation (same endpoint as page images)
# ─────────────────────────────────────────────────────────────────────────────

async def _runpod_generate(
    prompt: str,
    char_b64_list: list[str],
    art_style_prompt: str = "",
    aspect_ratio: str = "3:4",
    preserve_full_appearance: bool = False,
) -> Image.Image:
    """
    Submit an image job to RunPod (same endpoint as story pages).
    aspect_ratio: '3:4' for portrait cover (768×1024), '4:3' for landscape.
    preserve_full_appearance: if True, tell RunPod to copy face AND outfit from the portrait
    (used for Bedtime Mode where the AI portrait is the canonical character design).
    Returns a PIL Image.
    """
    headers = {
        "Authorization": f"Bearer {settings.RUNPOD_API_KEY}",
        "Content-Type": "application/json",
    }

    if aspect_ratio == "16:9":
        w, h = 1344, 768
    elif aspect_ratio == "3:4":
        w, h = 768, 1024
    elif aspect_ratio == "1:1":
        w, h = 1024, 1024
    else:
        w, h = 1024, 768

    # Inject art style as a hard prefix so it's the first instruction the model sees
    if art_style_prompt:
        full_prompt = f"Art style: {art_style_prompt}. " + prompt
    else:
        full_prompt = prompt

    # When portrait images are provided, inject a hard FACE REFERENCE LOCK at the very top.
    # Without this, RunPod ignores the reference images and generates entirely new characters.
    if char_b64_list:
        if preserve_full_appearance:
            # Bedtime Mode: the AI portrait IS the canonical character design.
            # Reproduce everything — face, hair, outfit, colours, style — exactly as shown.
            face_lock = (
                f"FULL CHARACTER REFERENCE LOCK: There are EXACTLY {len(char_b64_list)} character(s) attached. "
                f"Show ALL {len(char_b64_list)} character(s) and NO others. "
                "Reproduce each character EXACTLY as shown in their portrait — "
                "same face, skin tone, eye shape, hair colour and style, outfit, colours and accessories. "
                "Do not change any part of the character's appearance. "
                "The character must look identical to their portrait, placed naturally into the scene. "
            )
        else:
            # Quick Mode: real uploaded photos — copy the face/hair only, outfit from scene context.
            face_lock = (
                f"FACE REFERENCE LOCK: There are EXACTLY {len(char_b64_list)} reference portrait(s) attached. "
                f"Show ALL {len(char_b64_list)} character(s) and NO others — no extra people, no background crowds. "
                "You MUST reproduce the exact face of each character from their portrait — "
                "same skin tone, eye shape, nose, jaw structure, hair colour and texture. "
                "IGNORE the outfit shown in the portrait. "
                "Dress the character in clothing that fits the scene described below. "
                "The character must be immediately recognisable as the same person from their portrait. "
                "Do not invent a new face. Do not use a generic face. Use the attached portrait face. "
            )
        full_prompt = face_lock + full_prompt + f" STRICT COUNT: Show EXACTLY {len(char_b64_list)} character(s) — no more, no fewer. Do NOT add any extra characters, background people, crowds, or animals to the scene."

    payload: dict = {
        "input": {
            "prompt": full_prompt,
            "aspect_ratio": aspect_ratio,
            "width": w,
            "height": h,
        }
    }
    if char_b64_list:
        payload["input"]["images"] = char_b64_list

    last_err: str = ""
    data: dict = {}
    status: str = ""

    async with httpx.AsyncClient(timeout=30) as poll_client:
        for attempt in range(1, 4):
            async with httpx.AsyncClient(timeout=120) as client:
                resp = await client.post(settings.RUNPOD_URL, headers=headers, json=payload)
            resp.raise_for_status()
            data = orjson.loads(resp.content)
            job_id = data.get("id")
            status = data.get("status", "")

            if status not in ("COMPLETED", "FAILED") and job_id:
                status_url = f"{settings.RUNPOD_BASE}/status/{job_id}"
                for poll_attempt in range(100):
                    wait = min(2 * (1.5 ** poll_attempt), 8)
                    await asyncio.sleep(wait)
                    sr = await poll_client.get(status_url, headers=headers)
                    sr.raise_for_status()
                    data = orjson.loads(sr.content)
                    status = data.get("status", "")
                    if status in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
                        break

            if status == "COMPLETED":
                break

            err_str = str(data.get("error", "")).lower()
            last_err = str(data.get("error", data))

            if any(w in err_str for w in ["executiontimeout", "timed_out", "cancelled"]):
                print(f"[CoverBack] Attempt {attempt} timed out — retrying in 10s…")
                await asyncio.sleep(10)
                continue

            raise ValueError(f"RunPod cover job failed: {last_err}")

    if status != "COMPLETED":
        raise ValueError(f"RunPod cover job failed after {attempt} attempts: {last_err or status}")

    output = data.get("output")

    def _pick(v):
        return v[0] if isinstance(v, list) and v else v

    img_data = None
    if isinstance(output, list):
        img_data = _pick(output)
    elif isinstance(output, dict):
        img_data = (
            _pick(output.get("images"))
            or _pick(output.get("image"))
            or _pick(output.get("result"))
        )
    elif isinstance(output, str):
        img_data = output

    if not img_data:
        raise ValueError(f"No image in RunPod output: {str(output)[:200]}")

    if isinstance(img_data, str) and img_data.startswith(("http://", "https://")):
        async with httpx.AsyncClient(timeout=60) as dl_client:
            ir = await dl_client.get(img_data)
        ir.raise_for_status()
        return Image.open(io.BytesIO(ir.content)).convert("RGB")

    if isinstance(img_data, str) and "," in img_data:
        img_data = img_data.split(",", 1)[1]

    return Image.open(io.BytesIO(base64.b64decode(img_data))).convert("RGB")


# ─────────────────────────────────────────────────────────────────────────────
# TITLE GENERATION
# ─────────────────────────────────────────────────────────────────────────────

async def generate_title(story_text: str, occasion: str = "", q1: str = "") -> str:
    """
    Generate a short book title from the full story text.
    Returns a 2–5 word cinematic title string.
    """
    context_line = ""
    if occasion and occasion not in ("✨  Just love", ""):
        clean_occ = re.sub(r"^[^\s]+\s+", "", occasion).strip()
        context_line = f"This story was made for: {clean_occ}."
    if q1:
        context_line += f" It is about: {q1}."

    system = settings.PROMPT_TITLE_SYSTEM
    user = settings.PROMPT_TITLE_USER.format(
        context_line=context_line,
        story_text=story_text[:800]
    )
    try:
        title = await _llm(system, user, temp=0.9)
        title = title.strip('"\'*_ \n')
        return title if title else "Untitled"
    except Exception as e:
        print(f"[Title] Generation failed: {e}")
        return "Untitled"


async def generate_bedtime_title(story_prompt: str) -> str:
    """
    Generate a short magical kids story title from the bedtime story prompt.
    """
    system = settings.PROMPT_BEDTIME_TITLE_SYSTEM
    user = settings.PROMPT_BEDTIME_TITLE_USER.format(story_prompt=story_prompt)
    try:
        title = await _llm(system, user, temp=0.9)
        title = title.strip('"\'*_ \n')
        return title if title else "Untitled Adventure"
    except Exception as e:
        print(f"[BedtimeTitle] Generation failed: {e}")
        return "Untitled Adventure"


async def generate_title_options(story_text: str) -> list[str]:
    """
    Generate exactly 6 unique book title options for Quick Mode based on story context.
    """
    from story_mode.utils import _call_chip_api

    system = settings.PROMPT_TITLE_OPTIONS_QUICK_SYSTEM
    user = (
        f"Story snippet (first 1200 chars):\n{story_text[:1200]}\n\n"
        "Generate 6 unique, short, cinematic, emotionally resonant book titles "
        "(2 to 5 words each) for this story. "
        "Make sure the options cover a variety of emotional angles "
        "(some tender, some reflective, some poetic, some uplifting). "
        "JSON array of strings only."
    )
    titles = await _call_chip_api(system, user, n=6)
    if not titles:
        return [
            "A Quiet Turning Point",
            "What We Hold Close",
            "The Memory of Us",
            "Days We Remember",
            "Where the Light Fades",
            "A Promise Kept"
        ]
    return titles


async def generate_bedtime_title_options(story_prompt: str) -> list[str]:
    """
    Generate exactly 6 unique book title options for Bedtime Mode based on story prompt.
    """
    from story_mode.utils import _call_chip_api

    system = settings.PROMPT_TITLE_OPTIONS_BEDTIME_SYSTEM
    user = settings.PROMPT_TITLE_OPTIONS_BEDTIME_USER.format(story_prompt=story_prompt)
    titles = await _call_chip_api(system, user, n=6)
    if not titles:
        return [
            "The Midnight Adventure",
            "A Sparkle in the Dark",
            "The Wiggly Giggle Forest",
            "Where the Fireflies Dance",
            "Cozy Little Dreams",
            "The Dragon Who Found His Way"
        ]
    return titles


# ─────────────────────────────────────────────────────────────────────────────
# BACK COVER — BLURB GENERATION
# ─────────────────────────────────────────────────────────────────────────────

async def generate_back_blurb(story_text: str, mode: str = "quick") -> str:
    """
    Generate a short back-cover blurb (2–4 sentences).
    mode: 'quick' (emotional gift book) or 'bedtime' (kids adventure).
    """
    if mode == "bedtime":
        system = settings.PROMPT_BLURB_BEDTIME_SYSTEM
    else:
        system = settings.PROMPT_BLURB_QUICK_SYSTEM
    user = settings.PROMPT_BLURB_USER.format(story_text=story_text[:1000])
    try:
        return await _llm(system, user, temp=0.6)
    except Exception as e:
        print(f"[Blurb] Generation failed: {e}")
        if mode == "bedtime":
            return "A magical adventure awaits inside these pages. Sweet dreams begin here."
        return "A story that holds what words alone cannot say. Open these pages and remember."


# ─────────────────────────────────────────────────────────────────────────────
# COVER PROMPT GENERATION
# ─────────────────────────────────────────────────────────────────────────────

async def _extract_theme(story_text: str) -> tuple[str, str, str]:
    """Extract emotion, theme, and cover moment from story text via LLM."""
    system = settings.PROMPT_COVER_THEME_SYSTEM
    user = settings.PROMPT_COVER_THEME_USER.format(story_text=story_text[:1200])
    try:
        raw = await _llm(system, user, temp=0.3)
        emotion, theme, moment = "Wonder", "a quiet turning point", "a character looking into the horizon"
        for line in raw.splitlines():
            k, _, v = line.partition(":")
            k, v = k.strip().lower(), v.strip()
            if k == "emotion":       emotion = v
            elif k == "theme":       theme   = v
            elif k == "covermoment": moment  = v
        return emotion, theme, moment
    except Exception:
        return "Wonder", "a quiet turning point", "a character looking into the horizon"


async def _build_cover_prompt_quick(
    story_text: str,
    char_names: list[str],
    char_descs: list[str],
    art_style_prompt: str,
    title: str,
) -> str:
    """
    Build a full cover image prompt for Quick Mode (personalized book).
    Characters appear with their visual descriptions.
    Title is woven into the environment.
    """
    emotion, theme, moment = await _extract_theme(story_text)

    # Character anchors — @Name[desc] format for RunPod identity lock
    anchor_parts = []
    for name, desc in zip(char_names, char_descs):
        desc_clean = desc.strip() if desc else "casual warm outfit"
        anchor_parts.append(f"@{name}[{desc_clean}]")
    anchor_str = " ".join(anchor_parts)
    char_count = len(char_names)

    title_instruction = (
        f"The title '{title}' MUST be the most dominant visual element on the cover. "
        f"Place it prominently at the TOP of the image, spanning most of the width, "
        f"filling roughly 20–30% of the image height. "
        f"Render it as LARGE, bold, stylised illustrated lettering that matches the art style and emotional tone — "
        f"expressive brush strokes, warm colours, hand-painted feel, may include decorative flourishes or gradients. "
        f"The title must be CLEARLY READABLE and unmissable. Do NOT make it small, subtle, or hidden in the scene."
    ) if title and title != "Untitled" else "No text, no title, no words in the image."

    system = settings.PROMPT_COVER_QUICK_SYSTEM
    identity_note = (
        f"CRITICAL: The reference photo(s) provided show the real people in this story. "
        f"There are EXACTLY {char_count} character(s): {', '.join(char_names)}. "
        f"Show ALL {char_count} character(s) and NO others. "
        f"Preserve every person's exact face — skin tone, eye shape, nose, jaw, hair — "
        f"identically in the illustration. Do not alter, beautify or genericise any face. "
        f"Do NOT add any extra people, crowds, or background characters. "
    )
    try:
        user = settings.PROMPT_COVER_QUICK_USER.format(
            emotion=emotion,
            theme=theme,
            moment=moment,
            anchor_str=(anchor_str or 'no named characters'),
            char_names=(', '.join(char_names) or 'none'),
            title_instruction=title_instruction,
            art_style_prompt=art_style_prompt
        )
        prompt = await _llm(system, user, temp=0.5)
        return identity_note + prompt
    except Exception as e:
        print(f"[CoverPrompt/Quick] Failed: {e}")
        return (
            identity_note +
            f"{anchor_str}, {art_style_prompt}, "
            f"premium illustrated storybook cover, {moment}, "
            f"vibrant color harmony, iconic cinematic mood, atmospheric polish. "
            "CRITICAL: ONLY include the characters listed above. Do NOT add any extra characters, background people, or animals."
        )


async def _build_cover_prompt_bedtime(
    story_text: str,
    char_names: list[str],
    char_descs: list[str],
    art_style_prompt: str,
    title: str,
) -> str:
    """
    Build a cover image prompt for Bedtime Mode (kids adventure).
    More magical, colourful, warm. Title woven into the scene.
    """
    emotion, theme, moment = await _extract_theme(story_text)

    anchor_parts = []
    for name, desc in zip(char_names, char_descs):
        desc_clean = desc.strip() if desc else "colourful adventurous outfit"
        anchor_parts.append(f"@{name}[{desc_clean}]")
    anchor_str = " ".join(anchor_parts)
    char_count = len(char_names)

    title_instruction = (
        f"The title '{title}' MUST be the most dominant visual element on the cover. "
        f"Place it prominently at the TOP of the image, spanning most of the width, "
        f"filling roughly 20–30% of the image height. "
        f"Render it as LARGE, whimsical, magical illustrated lettering — "
        f"glowing, sparkling, with stars or soft magical light woven into and around the letters. "
        f"The title must be CLEARLY READABLE and unmissable. Do NOT make it small, subtle, or hidden in the scene."
    ) if title and title != "Untitled" else "No text in the image."

    system = settings.PROMPT_COVER_BEDTIME_SYSTEM
    char_count_note = (
        f"CRITICAL: Show EXACTLY {char_count} character(s): {', '.join(char_names)}. "
        f"Do NOT add any extra characters, background people, crowds, or animals. "
    )
    try:
        user = settings.PROMPT_COVER_BEDTIME_USER.format(
            emotion=emotion,
            moment=moment,
            anchor_str=(anchor_str or 'no named characters'),
            title_instruction=title_instruction,
            art_style_prompt=art_style_prompt
        )
        user = char_count_note + user
        return await _llm(system, user, temp=0.6)
    except Exception as e:
        print(f"[CoverPrompt/Bedtime] Failed: {e}")
        return (
            f"{anchor_str}, {art_style_prompt}, "
            f"magical children's storybook cover, vibrant enchanted world, "
            f"warm glowing light, full of wonder and adventure. "
            "CRITICAL: ONLY include the characters listed above. Do NOT add any extra characters, background people, or animals."
        )


async def _build_back_prompt_quick(
    story_text: str,
    char_names: list[str],
    char_descs: list[str],
    art_style_prompt: str,
) -> str:
    """Build back cover visual prompt for Quick Mode — scenic/atmospheric, no title text."""
    emotion, theme, moment = await _extract_theme(story_text)

    anchor_parts = []
    for name, desc in zip(char_names, char_descs):
        desc_clean = desc.strip() if desc else "casual warm outfit"
        anchor_parts.append(f"@{name}[{desc_clean}]")
    anchor_str = " ".join(anchor_parts)
    char_count = len(char_names)

    system = settings.PROMPT_BACK_QUICK_SYSTEM
    try:
        user = settings.PROMPT_BACK_QUICK_USER.format(
            emotion=emotion,
            theme=theme,
            anchor_str=(anchor_str or 'no characters needed'),
            art_style_prompt=art_style_prompt
        )
        if char_count:
            user = (
                f"CRITICAL: Show EXACTLY {char_count} character(s): {', '.join(char_names)}. "
                f"Do NOT add extra people or background figures. "
            ) + user
        prompt = await _llm(system, user, temp=0.5)
        return prompt + ", NO TEXT, NO WORDS, NO LETTERS, NO TITLE, VISUAL ONLY"
    except Exception as e:
        print(f"[BackPrompt/Quick] Failed: {e}")
        return (
            f"{anchor_str or ''}, {art_style_prompt}, "
            "scenic atmospheric back cover, premium storybook illustration, "
            "NO TEXT, NO WORDS, NO LETTERS. "
            "CRITICAL: ONLY include the characters listed above. Do NOT add any extra characters, background people, or animals."
        )


async def _build_back_prompt_bedtime(
    story_text: str,
    char_names: list[str],
    char_descs: list[str],
    art_style_prompt: str,
) -> str:
    """Build back cover visual prompt for Bedtime Mode — magical scene, no text."""
    emotion, theme, moment = await _extract_theme(story_text)

    anchor_parts = []
    for name, desc in zip(char_names, char_descs):
        desc_clean = desc.strip() if desc else "colourful outfit"
        anchor_parts.append(f"@{name}[{desc_clean}]")
    anchor_str = " ".join(anchor_parts)
    char_count = len(char_names)

    system = settings.PROMPT_BACK_BEDTIME_SYSTEM
    try:
        user = settings.PROMPT_BACK_BEDTIME_USER.format(
            emotion=emotion,
            theme=theme,
            moment=moment,
            anchor_str=(anchor_str or 'none needed'),
            art_style_prompt=art_style_prompt
        )
        if char_count:
            user = (
                f"CRITICAL: Show EXACTLY {char_count} character(s): {', '.join(char_names)}. "
                f"Do NOT add extra characters or background people. "
            ) + user
        prompt = await _llm(system, user, temp=0.6)
        return prompt + ", NO TEXT, NO WORDS, NO LETTERS, NO TITLE"
    except Exception as e:
        print(f"[BackPrompt/Bedtime] Failed: {e}")
        return (
            f"{anchor_str or ''}, {art_style_prompt}, "
            "cozy magical bedtime scene, warm glowing light, dreamy atmosphere, "
            "NO TEXT, NO WORDS, NO LETTERS. "
            "CRITICAL: ONLY include the characters listed above. Do NOT add any extra characters, background people, or animals."
        )


# ─────────────────────────────────────────────────────────────────────────────
# BACK COVER — BRANDING OVERLAY (PIL)
# ─────────────────────────────────────────────────────────────────────────────

def _load_brand_font(size: int, style: str = "playful") -> ImageFont.FreeTypeFont:
    """
    Load a bundled font from the nano public/fonts dir, with system fallbacks.
    Mirrors nano's _load_brand_font().
    """
    candidates: list[str] = []
    for f in _FONT_PRESETS.get(style, ["Nunito-VariableFont_wght.ttf"]):
        candidates.append(_os.path.join(_FONTS_DIR, f))
        candidates.append(f)                          # system-installed fallback

    for fallback in ["arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf", "Verdana.ttf"]:
        candidates.append(_os.path.join(_FONTS_DIR, fallback))
        candidates.append(fallback)

    for path in candidates:
        try:
            font = ImageFont.truetype(path, size)
            try:
                font.set_variation_by_name("Bold")
            except Exception:
                pass
            return font
        except Exception:
            pass
    return ImageFont.load_default()


def _get_backpage_branding_layout(w: int, h: int) -> dict:
    """
    Compute positions for the logo + tagline stack (bottom of back cover, portrait).
    Branding is shifted left of center so the QR code can sit to its right.
    Mirrors nano's _get_backpage_branding_layout().
    """
    logo_size = max(56, int(min(w, h) * BRAND_LOGO_SIZE_RATIO))

    # Measure tagline text
    measure_img = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(measure_img)
    tagline_font = _load_brand_font(max(16, int(logo_size * 0.24)), style="modern_sans")
    tagline_bbox = draw.textbbox((0, 0), BRAND_TAGLINE_TEXT, font=tagline_font)
    tagline_w = tagline_bbox[2] - tagline_bbox[0]
    tagline_h = tagline_bbox[3] - tagline_bbox[1]

    gap     = max(4, int(logo_size * 0.10))
    stack_w = max(logo_size, tagline_w)

    # Portrait: branding block sits at ~35% from left, leaving room for QR on the right
    max_stack_w = int(w * 0.75)
    if stack_w > max_stack_w:
        scale  = max_stack_w / stack_w
        logo_size = int(logo_size * scale)
    stack_x = int((w - stack_w) * 0.35)

    bottom_margin = int(h * 0.04)
    stack_h   = logo_size + gap + tagline_h
    stack_top = h - bottom_margin - stack_h

    logo_x    = stack_x + (stack_w - logo_size) // 2
    logo_y    = stack_top
    tagline_x = stack_x + (stack_w - tagline_w) // 2
    tagline_y = logo_y + logo_size + gap - tagline_bbox[1]

    pad_x     = max(10, int(logo_size * 0.18))
    pad_y     = max(4,  int(logo_size * 0.08))
    radius    = max(8,  int(logo_size * 0.12))

    return {
        "logo_size":         logo_size,
        "logo_x":            logo_x,
        "logo_y":            logo_y,
        "stack_x":           stack_x,
        "stack_w":           stack_w,
        "stack_top":         stack_top,
        "stack_h":           stack_h,
        "tagline_x":         tagline_x,
        "tagline_y":         tagline_y,
        "tagline_bbox":      tagline_bbox,
        "tagline_bg_pad_x":  pad_x,
        "tagline_bg_pad_y":  pad_y,
        "tagline_bg_radius": radius,
        "tagline_font":      tagline_font,
    }


def _add_branding_overlay(img: Image.Image) -> Image.Image:
    """
    Add Ghost logo + tagline pill to the bottom-left area of the back cover.
    Faithfully ported from nano's _add_backpage_branding().
    Returns an RGBA image.
    """
    img = img.convert("RGBA")
    w, h = img.size
    layout = _get_backpage_branding_layout(w, h)

    brand_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(brand_layer)

    # ── Logo ──────────────────────────────────────────────────────────────────
    logo_drawn = False
    if _os.path.exists(BRAND_LOGO_PATH):
        try:
            logo = Image.open(BRAND_LOGO_PATH).convert("RGBA")
            logo = logo.resize((layout["logo_size"], layout["logo_size"]), Image.LANCZOS)
            brand_layer.alpha_composite(logo, (layout["logo_x"], layout["logo_y"]))
            logo_drawn = True
        except Exception as e:
            print(f"[Branding] Logo load failed: {e}")

    if not logo_drawn:
        # Fallback: draw a circle with a "G"
        draw.ellipse(
            (
                layout["logo_x"], layout["logo_y"],
                layout["logo_x"] + layout["logo_size"],
                layout["logo_y"] + layout["logo_size"],
            ),
            fill=(245, 245, 245, 255),
        )
        icon_font = _load_brand_font(max(16, int(layout["logo_size"] * 0.62)), style="modern_sans")
        gb = draw.textbbox((0, 0), "G", font=icon_font)
        gx = layout["logo_x"] + (layout["logo_size"] - (gb[2] - gb[0])) // 2
        gy = layout["logo_y"] + (layout["logo_size"] - (gb[3] - gb[1])) // 2 - gb[1]
        draw.text((gx, gy), "G", fill=(20, 20, 20, 255), font=icon_font)

    # ── Tagline pill ──────────────────────────────────────────────────────────
    tbb  = layout["tagline_bbox"]
    px   = layout["tagline_bg_pad_x"]
    py   = layout["tagline_bg_pad_y"]
    draw.rounded_rectangle(
        (
            layout["tagline_x"] + tbb[0] - px,
            layout["tagline_y"] + tbb[1] - py,
            layout["tagline_x"] + tbb[2] + px,
            layout["tagline_y"] + tbb[3] + py,
        ),
        radius=layout["tagline_bg_radius"],
        fill=BRAND_TAGLINE_BG,
    )
    draw.text(
        (layout["tagline_x"], layout["tagline_y"]),
        BRAND_TAGLINE_TEXT,
        fill=(255, 255, 255, 255),
        font=layout["tagline_font"],
    )

    return Image.alpha_composite(img, brand_layer)


def _add_backpage_qr(img: Image.Image, qr_url: Optional[str] = None) -> Image.Image:
    """
    Add a QR code to the bottom-right of the back cover, vertically aligned
    with the branding block on the left.
    Faithfully ported from nano's _add_backpage_qr().
    Returns an RGBA image (or the unchanged image if no URL).
    """
    resolved = (qr_url or DEFAULT_QR_URL or "").strip()
    if not resolved:
        return img

    try:
        import qrcode as _qrcode
    except ImportError:
        print("[QR] qrcode library not installed — skipping QR code.")
        return img

    try:
        img = img.convert("RGBA")
        w, h = img.size
        layout = _get_backpage_branding_layout(w, h)

        qr_size = max(56, int(min(w, h) * QR_SIZE_RATIO))

        qr = _qrcode.QRCode(
            error_correction=_qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=2,
        )
        qr.add_data(resolved)
        qr.make(fit=True)
        qr_raw = qr.make_image(fill_color="black", back_color="white")
        # Extract underlying PIL image to resolve IDE type analysis warning
        qr_img = getattr(qr_raw, "_img", qr_raw)

        try:
            resample_filter = Image.Resampling.NEAREST
        except AttributeError:
            resample_filter = Image.NEAREST

        qr_img = qr_img.convert("RGBA").resize((qr_size, qr_size), resample_filter)

        # Align QR bottom with the branding block bottom
        branding_bottom  = layout["stack_top"] + layout["stack_h"]
        branding_center_y = layout["stack_top"] + layout["stack_h"] // 2

        margin = max(10, int(min(w, h) * QR_MARGIN_RATIO))
        # Mirror the leftward shift so QR is the same distance from the right
        branding_shift = (w - layout["stack_w"]) // 2 - layout["stack_x"]
        x_margin = margin + max(0, branding_shift)
        x = w - qr_size - x_margin

        y = max(0, branding_center_y - qr_size // 2)
        y = min(y, branding_bottom - qr_size)

        img.alpha_composite(qr_img, (x, y))
    except Exception as e:
        print(f"[QR] Failed to add QR: {e}")

    return img



def compose_cover_or_back(img: Image.Image) -> Image.Image:
    """
    Resize the cover/back to 2400×2400 (8×8 in @ 300 DPI).
    RunPod generates 1024×1024 (1:1); upscaling with LANCZOS is safe for print.
    """
    img_rgb = img.convert("RGB")
    src_w, src_h = img_rgb.size
    canvas = img_rgb.resize((2400, 2400), Image.LANCZOS)
    print(f"[ComposeCover] {src_w}×{src_h} → 2400×2400@300dpi")
    return canvas


# ─────────────────────────────────────────────────────────────────────────────
# PUBLIC API — generate_cover_and_back
# ─────────────────────────────────────────────────────────────────────────────

def build_dedication_line(
    recipient_name: str,
    occasion_date: str,
    author_name: str,
    author_relationship: str,
) -> str:
    """
    Build a signed dedication, e.g. "For Aria — June 14, 2026. With love, Mom".
    Missing segments are omitted; returns "" when there is nothing to sign.
    """
    import datetime
    from utils.date_utils import compute_milestone, format_display_date

    recipient_name = (recipient_name or "").strip()
    signer = (author_name or "").strip() or (author_relationship or "").strip()
    if not recipient_name and not signer:
        return ""

    date_part = ""
    if (occasion_date or "").strip():
        try:
            milestone = compute_milestone(datetime.date.fromisoformat(occasion_date.strip()))
            if milestone:
                date_part = format_display_date(milestone["next_occurrence"])
        except ValueError:
            pass

    parts = []
    if recipient_name:
        parts.append(f"For {recipient_name} — {date_part}." if date_part else f"For {recipient_name}.")
    elif date_part:
        parts.append(f"{date_part}.")
    if signer:
        parts.append(f"With love, {signer}")
    return " ".join(parts)


async def generate_cover_and_back(
    pages_text: list[str],           # story page texts / context (in order)
    char_names:  list[str],           # character names
    char_descs:  list[str],           # character visual descriptions (parallel to names)
    char_b64s:   list[str],           # character reference photos as base64 (parallel to names)
    art_style_prompt: str,            # RunPod art style string (from ART_STYLE_LABEL_MAP / BEDTIME_ART_STYLES)
    mode: str = "quick",              # "quick" or "bedtime"
    story_title: str = "",            # pre-supplied title; generated if empty
    occasion: str = "",               # used for title context
    q1: str = "",                     # used for title context
    qr_url: Optional[str] = None,     # URL encoded in the back-cover QR code (falls back to DEFAULT_QR_URL)
    dedication: str = "",             # signed dedication line — appended to back_blurb if present
) -> dict:
    """
    Generate cover + back cover images for a completed storybook.

    Returns:
    {
        "title":            str,
        "back_blurb":       str,
        "cover_b64":        str,   # base64 JPEG
        "back_b64":         str,   # base64 JPEG (with branding + QR)
        "cover_prompt":     str,
        "back_prompt":      str,
        "dedication":       str,
        "error":            str | None
    }
    """
    full_story = "\n\n".join(pages_text)
    result: dict = {
        "title": story_title or "",
        "back_blurb": "",
        "cover_b64": None,
        "back_b64":  None,
        "cover_prompt": "",
        "back_prompt": "",
        "dedication": dedication or "",
        "error": None,
    }

    try:
        # ── Steps 1+2 in parallel: title + blurb ─────────────────────────────
        print("[CoverBack] Generating title and blurb in parallel…")
        if not result["title"]:
            result["title"], result["back_blurb"] = await asyncio.gather(
                generate_title(full_story, occasion=occasion, q1=q1),
                generate_back_blurb(full_story, mode=mode),
            )
        else:
            result["back_blurb"] = await generate_back_blurb(full_story, mode=mode)
        if dedication:
            result["back_blurb"] = result["back_blurb"].rstrip() + "\n\n" + dedication
        print(f"[CoverBack] Title: {result['title']}")

        # ── Step 3: Build cover + back prompts in parallel ────────────────────
        print("[CoverBack] Building cover and back prompts in parallel…")
        if mode == "bedtime":
            cover_prompt, back_prompt = await asyncio.gather(
                _build_cover_prompt_bedtime(full_story, char_names, char_descs, art_style_prompt, result["title"]),
                _build_back_prompt_bedtime(full_story, char_names, char_descs, art_style_prompt),
            )
        else:
            cover_prompt, back_prompt = await asyncio.gather(
                _build_cover_prompt_quick(full_story, char_names, char_descs, art_style_prompt, result["title"]),
                _build_back_prompt_quick(full_story, char_names, char_descs, art_style_prompt),
            )
        result["cover_prompt"] = cover_prompt
        result["back_prompt"]  = back_prompt

        # ── Steps 4+5: Generate cover + back images in parallel ───────────────
        print("[CoverBack] Generating cover and back images in parallel…")
        cover_result, back_result = await asyncio.gather(
            _runpod_generate(
                cover_prompt, char_b64s,
                art_style_prompt=art_style_prompt,
                aspect_ratio="1:1",
                preserve_full_appearance=True,
            ),
            _runpod_generate(
                back_prompt, char_b64s,
                art_style_prompt=art_style_prompt,
                aspect_ratio="1:1",
                preserve_full_appearance=True,
            ),
            return_exceptions=True,
        )

        errors: list[str] = []

        if isinstance(cover_result, Exception):
            print(f"[CoverBack] Cover image FAILED: {cover_result}")
            errors.append(f"Cover image failed: {cover_result}")
        else:
            cover_img = compose_cover_or_back(cover_result)
            result["cover_b64"] = pil_to_b64(cover_img)
            print(f"[CoverBack] Cover image: {cover_img.size}")

        if isinstance(back_result, Exception):
            print(f"[CoverBack] Back image FAILED: {back_result}")
            errors.append(f"Back image failed: {back_result}")
        else:
            back_img = compose_cover_or_back(back_result)
            back_img = back_img.convert("RGBA")
            back_img = _add_branding_overlay(back_img)
            back_img = _add_backpage_qr(back_img, qr_url)
            result["back_b64"] = pil_to_b64(back_img.convert("RGB"))
            print(f"[CoverBack] Back image: {back_img.size}")

        if errors:
            result["error"] = " | ".join(errors)

    except Exception as e:
        traceback.print_exc()
        result["error"] = str(e)

    return result
