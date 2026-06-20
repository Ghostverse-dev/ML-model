"""
Cover and Back Cover Generation Service (Nano Banana Flow)
Ported from story cover logic — uses NanaBanana instead of HiDream.
"""
import hashlib
import json
import os
import re
import time
import uuid
import random
import base64
import logging
import tempfile
import httpx
import qrcode
import asyncio
from io import BytesIO
from typing import Tuple, List, Optional
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field
from fastapi import APIRouter, HTTPException

from core.config import settings
from core.llm import call_llm
from core.db import render_prompt, render_functions, PromptKeys, FunctionKeys
from images.service import (
    parse_character_tags,
    build_character_reference_map,
    build_final_prompt,
    optimized_s3_image_to_data_uri,
    get_runpod_client,
    _retry_operation,
)
from titles.service import generate_titles_internal
from utils.s3_fetch import get_character_keys_map
from utils.text_utils import clean_unregistered_anchors

logger = logging.getLogger("storybook_api")

router = APIRouter()

TEMP_DIR = tempfile.gettempdir()
BRAND_LOGO_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "public", "cropped_circle_image (1).png"))
# _COVER_STYLE_PRESETS_PATH removed - now managed in MongoDB 'functions' collection


# ── Style Presets ─────────────────────────────────────────────────────────────

async def _get_art_style_instructions(art_style_name: str | None) -> str:
    """Fetch art style instructions from MongoDB 'functions' collection."""
    artstyle_key = (art_style_name or "hyperrealistic").strip().lower()
    try:
        all_art_styles = await render_functions(FunctionKeys.ART_VISUAL_STYLES)
        if isinstance(all_art_styles, dict):
            # Normalize keys to lowercase for matching
            all_art_styles = {k.lower(): v for k, v in all_art_styles.items()}
            return all_art_styles.get(artstyle_key, artstyle_key)
        return artstyle_key
    except Exception as e:
        logger.error("Failed to load art styles from DB: %s", e)
        return artstyle_key


# ── Font Helpers ──────────────────────────────────────────────────────────────

# Absolute path to bundled fonts shipped with the repo
_PUBLIC_FONTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "public", "fonts"))


def _load_brand_font(size: int, style: str = "playful") -> ImageFont.FreeTypeFont:
    presets = settings.BRAND_FONT_PRESETS
    candidates = presets.get(style, ["Nunito-VariableFont_wght.ttf"])

    resolved: list[str] = []
    for f in candidates:
        # Prefer bundled fonts from public/fonts/
        resolved.append(os.path.join(_PUBLIC_FONTS_DIR, f))
        # Also try raw name (system-installed fallback)
        resolved.append(f)

    extra_fallbacks = ["arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf", "Verdana.ttf"]
    for f in extra_fallbacks:
        resolved.append(os.path.join(_PUBLIC_FONTS_DIR, f))
        resolved.append(f)

    for font_path in resolved:
        try:
            font = ImageFont.truetype(font_path, size)
            # Force bold weight for variable fonts
            try:
                font.set_variation_by_name("Bold")
            except Exception:
                # Not a variable font or Bold axis unavailable — use as-is
                pass
            return font
        except Exception:
            pass
    return ImageFont.load_default()


# ── Back Page Branding Layout ─────────────────────────────────────────────────

def _get_backpage_branding_layout(w: int, h: int, orientation: str = "Portrait") -> dict:
    logo_size = max(56, int(min(w, h) * settings.BRAND_LOGO_SIZE_RATIO))
    measure_img = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    draw = ImageDraw.Draw(measure_img)

    brand_tagline = settings.BRAND_TAGLINE_TEXT.strip()

    tagline_font = _load_brand_font(max(16, int(logo_size * 0.24)), style="modern_sans")

    tagline_bbox = draw.textbbox((0, 0), brand_tagline, font=tagline_font)
    tagline_w = tagline_bbox[2] - tagline_bbox[0]
    tagline_h = tagline_bbox[3] - tagline_bbox[1]

    gap = max(4, int(logo_size * 0.10))
    stack_w = max(logo_size, tagline_w)
    
    # Re-centering for all modes for stability, 
    # but using a narrower stack width constraint for Portrait.
    if orientation.lower() == "portrait":
        # Ensure branding doesn't exceed 75% of portrait width to leave room for QR
        max_stack_w = int(w * 0.75)
        if stack_w > max_stack_w:
             scale_factor = max_stack_w / stack_w
             logo_size = int(logo_size * scale_factor)
        
        # Shift branding even further to the left (35% of remaining space instead of 40%)
        stack_x = int((w - stack_w) * 0.35)
    else:
        stack_x = (w - stack_w) // 2
    
    # Keep it at the bottom with a consistent small margin.
    bottom_margin = int(h * 0.04)
    if orientation.lower() == "landscape":
        # Shift branding up slightly for landscape to avoid feeling too "squashed" 
        # at the bottom of the wider canvas.
        bottom_margin = int(h * 0.08)

    stack_h = logo_size + gap + tagline_h
    stack_top = h - bottom_margin - stack_h

    logo_x = stack_x + (stack_w - logo_size) // 2
    logo_y = stack_top
    tagline_x = stack_x + (stack_w - tagline_w) // 2
    tagline_y = logo_y + logo_size + gap - tagline_bbox[1]
    
    tagline_bg_pad_x = max(10, int(logo_size * 0.18))
    tagline_bg_pad_y = max(4, int(logo_size * 0.08))
    tagline_bg_radius = max(8, int(logo_size * 0.12))

    return {
        "logo_size": logo_size,
        "logo_x": logo_x,
        "logo_y": logo_y,
        "stack_x": stack_x,
        "stack_w": stack_w,
        "stack_top": stack_top,
        "stack_h": stack_h,
        "tagline_x": tagline_x,
        "tagline_y": tagline_y,
        "tagline_bbox": tagline_bbox,
        "tagline_bg_pad_x": tagline_bg_pad_x,
        "tagline_bg_pad_y": tagline_bg_pad_y,
        "tagline_bg_radius": tagline_bg_radius,
        "tagline_font": tagline_font,
    }


async def _add_backpage_branding(base_img: Image.Image, orientation: str = "Portrait") -> Image.Image:
    """Add brand logo and text using asyncio.to_thread for PIL."""
    def _sync_branding():
        try:
            nonlocal base_img
            base_img = base_img.convert("RGBA")
            w, h = base_img.size
            layout = _get_backpage_branding_layout(w, h, orientation)

            brand_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(brand_layer)

            logo_drawn = False
            if os.path.exists(BRAND_LOGO_PATH):
                try:
                    logo = Image.open(BRAND_LOGO_PATH).convert("RGBA")
                    logo = logo.resize((layout["logo_size"], layout["logo_size"]), Image.LANCZOS)
                    brand_layer.alpha_composite(logo, (layout["logo_x"], layout["logo_y"]))
                    logo_drawn = True
                except Exception:
                    pass

            if not logo_drawn:
                draw.ellipse(
                    (
                        layout["logo_x"],
                        layout["logo_y"],
                        layout["logo_x"] + layout["logo_size"],
                        layout["logo_y"] + layout["logo_size"],
                    ),
                    fill=(245, 245, 245, 255)
                )
                icon_font = _load_brand_font(max(16, int(layout["logo_size"] * 0.62)), style="modern_sans")
                g_bbox = draw.textbbox((0, 0), "G", font=icon_font)
                g_w = g_bbox[2] - g_bbox[0]
                g_h = g_bbox[3] - g_bbox[1]
                g_x = layout["logo_x"] + (layout["logo_size"] - g_w) // 2
                g_y = layout["logo_y"] + (layout["logo_size"] - g_h) // 2 - g_bbox[1]
                draw.text((g_x, g_y), "G", fill=(20, 20, 20, 255), font=icon_font)

            tagline_bbox = layout["tagline_bbox"]
            draw.rounded_rectangle(
                (
                    layout["tagline_x"] + tagline_bbox[0] - layout["tagline_bg_pad_x"],
                    layout["tagline_y"] + tagline_bbox[1] - layout["tagline_bg_pad_y"],
                    layout["tagline_x"] + tagline_bbox[2] + layout["tagline_bg_pad_x"],
                    layout["tagline_y"] + tagline_bbox[3] + layout["tagline_bg_pad_y"],
                ),
                radius=layout["tagline_bg_radius"],
                fill=settings.BRAND_TAGLINE_BG_FILL
            )
            draw.text(
                (layout["tagline_x"], layout["tagline_y"]),
                settings.BRAND_TAGLINE_TEXT.strip(),
                fill=(255, 255, 255, 255),
                font=layout["tagline_font"]
            )

            return Image.alpha_composite(base_img, brand_layer)
        except Exception as e:
            logger.warning("Failed to add branding: %s", e)
            return base_img
            
    return await asyncio.to_thread(_sync_branding)


# ── QR Code ───────────────────────────────────────────────────────────────────

def _resolve_qr_url(qr_url: Optional[str]) -> Optional[str]:
    if qr_url is None:
        candidate = (settings.DEFAULT_QR_URL or "").strip()
        return candidate or None
    if isinstance(qr_url, str):
        cleaned = qr_url.strip()
        return cleaned or None
    return None


async def _add_backpage_qr(base_img: Image.Image, qr_url: Optional[str], orientation: str = "Portrait") -> Image.Image:
    """Add QR code to the back page using asyncio.to_thread."""
    resolved_url = _resolve_qr_url(qr_url)
    if not resolved_url:
        return base_img

    def _sync_qr():
        nonlocal base_img
        try:
            base_img = base_img.convert("RGBA")
            w, h = base_img.size

            qr_size = int(min(w, h) * settings.QR_SIZE_RATIO)
            qr_size = max(56, qr_size)

            qr = qrcode.QRCode(
                error_correction=qrcode.constants.ERROR_CORRECT_M,
                box_size=10,
                border=2
            )
            qr.add_data(resolved_url)
            qr.make(fit=True)
            qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGBA")
            qr_img = qr_img.resize((qr_size, qr_size), Image.NEAREST)

            # Align QR bottom with the branding block bottom for visual cohesion
            layout = _get_backpage_branding_layout(w, h, orientation)
            branding_bottom = layout["stack_top"] + layout["stack_h"]

            margin = max(10, int(min(w, h) * settings.QR_MARGIN_RATIO))
            x_margin = margin
            if orientation.lower() == "landscape":
                x_margin += int(w * 0.04)  # nudge QR left in landscape
            elif orientation.lower() == "portrait":
                # Mirror the same leftward shift applied to the branding block.
                # Branding centered would be (w - stack_w) // 2; actual is stack_x.
                # The difference is how far left the branding moved — QR matches that.
                branding_shift = (w - layout["stack_w"]) // 2 - layout["stack_x"]
                x_margin += max(0, branding_shift)

            x = w - qr_size - x_margin
            # Vertically center QR within the branding block height; clamp so it doesn't overflow
            branding_center_y = layout["stack_top"] + layout["stack_h"] // 2
            y = max(0, branding_center_y - qr_size // 2)
            # Never let QR go below the branding bottom
            y = min(y, branding_bottom - qr_size)

            base_img.alpha_composite(qr_img.convert("RGBA"), (x, y))
        except Exception as e:
            logger.warning("Failed to add QR: %s", e)

        return base_img
        
    return await asyncio.to_thread(_sync_qr)


# ── Character Selection ───────────────────────────────────────────────────────

def _cover_prompt_mentions_character(prompt_text: str, name: str) -> bool:
    pattern = r"(?<!\w)" + re.escape(name.strip()) + r"(?!\w)"
    return bool(re.search(pattern, prompt_text, flags=re.IGNORECASE))


def _select_cover_characters(character_names: List[str], prompt_text: str) -> List[str]:
    """Limit to MAX_COVER_CHARACTERS, preferring those mentioned in the prompt."""
    if len(character_names) <= settings.MAX_COVER_CHARACTERS:
        return list(character_names)
    mentioned = [name for name in character_names if _cover_prompt_mentions_character(prompt_text, name)]
    selected = mentioned[:settings.MAX_COVER_CHARACTERS]
    if len(selected) < settings.MAX_COVER_CHARACTERS:
        for name in character_names:
            if name not in selected:
                selected.append(name)
            if len(selected) >= settings.MAX_COVER_CHARACTERS:
                break
    return selected


# ── Image Generation via NanaBanana ──────────────────────────────────────────

async def _runpod_nanobanana_generate(
    prompt: str,
    user_id: str,
    orientation: str = "Portrait",
    fallback_characters: List[str] = None,
) -> str:
    """Generate an image via Nano Banana and return base64."""
    o = orientation.strip().lower()
    aspect_ratio = "3:4" if o == "portrait" else "4:3" if o == "landscape" else "1:1"

    has_tags = bool(parse_character_tags(prompt))
    dummy_page = [{"page": 1, "prompt": prompt}]
    encoded_images: list[str] = []

    if user_id:
        character_keys_map = await get_character_keys_map(user_id)
        
        # 1. Extract what's explicitly in the prompt tags
        try:
            character_to_keys = await build_character_reference_map(dummy_page, character_keys_map)
        except ValueError:
            # No tags found in the actual prompt, which is expected for scenic shots
            character_to_keys = {}
        
        # 2. If prompt has NO tags, but we have fallback characters, use them as style references
        if not character_to_keys and fallback_characters:
            # Construct a dummy string with tags to trigger build_character_reference_map
            fallback_tag_str = " ".join([f"@{c}" for c in fallback_characters])
            fallback_page = [{"page": 1, "prompt": fallback_tag_str}]
            try:
                character_to_keys = await build_character_reference_map(fallback_page, character_keys_map)
            except ValueError:
                character_to_keys = {}

        if character_to_keys:

            local_keys: list[str] = []
            for keys in character_to_keys.values():
                for k in keys:
                    local_keys.append(k)
                    
            async def _encode_one(k):
                return await optimized_s3_image_to_data_uri(k)
                
            enc_tasks = [_encode_one(key) for key in local_keys]
            enc_results = await asyncio.gather(*enc_tasks)
            encoded_images = [r for r in enc_results if r]
            
            # Use identity lock only if the prompt actually HAS tags
            if has_tags:
                final_prompt, _ = await build_final_prompt(prompt, character_to_keys)
            else:
                final_prompt = prompt
        else:
            final_prompt = prompt
    else:
        final_prompt = prompt


    nb_client = get_runpod_client()
    
    async def _do_generate():
        jid = await nb_client.submit_job(
            prompt=final_prompt,
            images=encoded_images if encoded_images else [],
            resolution="1k",
            aspect_ratio=aspect_ratio,
            output_format="png",
            enable_base64_output=True,
        )
        stat = await nb_client.poll_status(jid)
        b64, burl = nb_client.extract_output_artifacts(stat)
        if b64: return b64
        if burl:
            async with httpx.AsyncClient() as client_http:
                resp = await client_http.get(burl)
                resp.raise_for_status()
                return base64.b64encode(resp.content).decode("utf-8")
        raise RuntimeError("No image output from Nano Banana")

    return await _retry_operation(_do_generate, operation_name="Cover/Back Page", max_attempts=3)


# ── Cover Style Preset Selection ──────────────────────────────────────────────

# Style detection removed - now explicitly controlled via art_styles parameter



# ── Title Auto-Generation ─────────────────────────────────────────────────────

async def _auto_generate_title(full_story_text: str, genre: str) -> Optional[str]:
    try:
        titles = await generate_titles_internal(full_story_text, genre)
        return titles[0] if titles else None
    except Exception:
        return "Untitled Story"


# ── Cover Prompt Generation ───────────────────────────────────────────────────

def _process_character_tags(prompt_raw: str, selected_names: List[str]) -> Tuple[str, str]:
    """Extract clothing desc, remove brackets from raw, and return (anchor_prefix, cleaned_raw)."""
    character_descriptions = {}
    bracketed_pattern = r'@([\w\s]+?)\[([^\]]*?)\]'
    for match in re.finditer(bracketed_pattern, prompt_raw):
        name = match.group(1).strip()
        desc = match.group(2).strip()
        def norm(n): return n.lower().replace("_", " ").strip()
        for sel_name in selected_names:
            if norm(name) == norm(sel_name):
                character_descriptions[sel_name] = desc

    def remove_bracketed(match):
        return match.group(1).strip()

    cleaned_raw_prompt = re.sub(bracketed_pattern, remove_bracketed, prompt_raw)

    anchor_parts = []
    for name in selected_names:
        desc = character_descriptions.get(name, "")
        anchor_parts.append(f"@{name}[{desc}]")
    
    anchor_prefix = " ".join(anchor_parts)
    return anchor_prefix, cleaned_raw_prompt

async def _generate_cover_prompt(
    full_story_text: str,
    character_names: List[str],
    genre: str,
    story_title: str,
    cover_style_text: str,
) -> str:
    """Build a raw cover image prompt via LLM."""
    condensed = full_story_text.strip()
    character_list = ", ".join(character_names) if character_names else ""

    theme_prompt = await render_prompt(PromptKeys.THEME_EXTRACT_PROMPT, condensed_story=condensed)
    theme_resp = await call_llm(
        model=settings.STORY_MODEL,
        messages=[{"role": "user", "content": theme_prompt}],
        temperature=0.3,
        purpose="cover_theme_extraction",
    )
    theme_raw = (theme_resp.choices[0].message.content or "").strip()

    emotion, theme, cover_intent, cover_moment = "Wonder", "a quiet turning point", "RELATIONAL", None
    for line in theme_raw.splitlines():
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if not value: continue
        if key == "emotion": emotion = value.upper().split(".")[0]
        elif key == "storytheme": theme = value.rstrip(".")
        elif key == "intent": cover_intent = value.upper().split(".")[0]
        elif key == "covermoment": cover_moment = value.rstrip(".")

    cover_system = await render_prompt(PromptKeys.COVER_SYSTEM_PROMPT, cover_intent=cover_intent, cover_style_text=cover_style_text)
    cover_request = await render_prompt(PromptKeys.COVER_REQUEST, story_title=story_title, condensed_story=condensed, character_descriptions=character_list, genre=genre, emotion=emotion, theme=theme, cover_moment=cover_moment)

    if character_names:
        cover_request += (
            f"\n\nWhen characters appear on the cover, use only the exact provided character names. "
            f"If multiple characters are shown, include at most {settings.MAX_COVER_CHARACTERS} named characters. "
            f"CRITICAL RULE FOR BRACKETS: You MUST use the format @Name[clothing description]. "
            f"Inside the brackets, ONLY describe the character's CLOTHES (e.g. @Name[wearing a blue jacket]). "
            f"Do NOT put facial expressions, age, attitudes, or actions inside the brackets! Extrapolate suitable clothing from the story gist."
        )

    if story_title:
        cover_request += (
            f"\n\nTITLE INTEGRATION: You MUST include the story title '{story_title}' ONLY ONCE, "
            f"integrated SEAMLESSLY and artistically into the environment (e.g., written in the sand, "
            f"carved into wood, formed by clouds, or glowing in the atmosphere). "
            f"The text MUST be a beautiful, organic part of the scene's style and atmosphere. "
            f"CRITICAL: Do NOT place a traditional plain title heading or text overlay at the top or bottom of the image. "
            f"ONLY use the seamless environmental integration described above."
            f"Do NOT include any other text like author names or price tags."
        )
    else:
        cover_request += (
            f"\n\nDo NOT include any text, titles, words, or letters in the visual description. Pure visual illustration only."
        )

    resp = await call_llm(
        model=settings.STORY_MODEL,
        messages=[{"role": "system", "content": cover_system}, {"role": "user", "content": cover_request}],
        temperature=0.4,
        purpose="generate_cover_prompt",
    )
    return (resp.choices[0].message.content or "").strip()


# ── Final Cover Prompt Assembly ───────────────────────────────────────────────

def _build_final_cover_prompt(
    cover_prompt_raw: str,
    cover_style_text: str,
    character_names: List[str],
    story_title: str,
) -> str:
    """Assemble final cover prompt: @Name anchors + style + raw LLM prompt."""
    selected = _select_cover_characters(character_names, cover_prompt_raw)
    anchor_prefix, cleaned_raw_prompt = _process_character_tags(cover_prompt_raw, selected)

    parts = [
        anchor_prefix if anchor_prefix else "",
        cover_style_text or "",
        "premium illustrated storybook cover, vibrant color harmony, atmospheric polish",
        "iconic storybook cover moment, emotionally elevated and timeless, book-quality illustration",
        cleaned_raw_prompt,
    ]
    return ", ".join(p for p in parts if p)


# ── Back Cover Blurb + Prompt ─────────────────────────────────────────────────

async def _generate_back_blurb_and_prompt(
    full_story_text: str,
    genre: str,
    character_names: List[str],
    cover_style_text: str,
) -> Tuple[str, str]:
    """Generate back cover blurb text and visual image prompt."""
    condensed = full_story_text.strip()
    back_sys = await render_prompt(PromptKeys.BACK_BLURB_SYSTEM, genre=genre)
    try:
        resp = await call_llm(
            model=settings.STORY_MODEL,
            messages=[
                {"role": "system", "content": back_sys},
                {"role": "user", "content": "Story gist:\n" + condensed}
            ],
            temperature=0.5,
            purpose="generate_back_blurb",
        )
        blurb = (resp.choices[0].message.content or "").strip()
    except Exception:
        blurb = "A heartfelt journey unfolds within these pages, capturing emotion, growth, and quiet wonder."

    back_visual_sys = await render_prompt(PromptKeys.BACK_VISUAL_SYSTEM, genre=genre, cover_style_text=cover_style_text)
    if character_names:
        # Programmatically soften the strict 'NO humans' rule in the system prompt to allow for the requested characters.
        back_visual_sys = back_visual_sys.replace("- NO humans, NO people, NO silhouettes, NO characters", "- Characters MUST be present and seamlessly integrated into the scene")

    back_msg = "Story:\n" + condensed + "\n\nExtract strongest non-human imagery for a professional scenic back cover."

    if character_names:
        back_msg += (
            f"\n\nCharacter Integration: For this specific back cover, please include the following characters: {', '.join(character_names)}. "
            f"SEAMLESS INTEGRATION: Characters MUST be naturally integrated into the environment's lighting, shadows, and atmospheric texture. Avoid a cutout or foreground-only look; they should feel like an organic part of the scene. "
            f"CRITICAL RULE FOR BRACKETS: You MUST use the format @Name[clothing description]. "
            f"Inside the brackets, ONLY describe the character's CLOTHES (e.g. @Name[wearing a blue jacket]). "
            f"Do NOT put facial expressions, age, attitudes, or actions inside the brackets! Extrapolate suitable clothing from the story context."
        )


    resp_visual = await call_llm(
        model=settings.STORY_MODEL,
        messages=[
            {"role": "system", "content": back_visual_sys},
            {"role": "user", "content": back_msg}
        ],
        purpose="generate_back_visual_prompt",
    )
    back_prompt_raw = (resp_visual.choices[0].message.content or "").strip()
    if not back_prompt_raw.rstrip(".").lower():
        back_prompt_raw = "ultra HD, 8k, photorealistic quiet room, warm desk lamp glow, Hyperrealism."
    
    # Reinforce no text for back cover
    back_prompt_raw += ", NO TEXT, NO WORDS, VISUAL ONLY"


    suffix_map = await render_functions(FunctionKeys.SUFFIX_MAP, genre=genre, cover_style_text=cover_style_text)
    genre_key = genre.rstrip(". ").lower() if genre else ""
    suffix = suffix_map.get(genre_key, "") if isinstance(suffix_map, dict) else ""
    
    anchor_prefix, cleaned_back_raw = _process_character_tags(back_prompt_raw, character_names)


    
    # For back covers, we steer the style language toward scenic depth while allowing characters.
    back_style_text = (cover_style_text or "")
    if "primary subject in foreground" in back_style_text.lower():
        # Modify the subject instructions to be more scenic/environmental even if characters are present
        back_style_text = back_style_text.replace("strong primary subject in foreground with clear silhouette and emotional presence", "emotionally resonant characters integrated into a professional atmospheric scenic composition")
        back_style_text = back_style_text.replace("high detail in face, fabric, and textures with natural skin rendering", "high detail in both characters and environmental textures with natural lighting continuity")


    parts = [
        anchor_prefix if anchor_prefix else "",
        back_style_text,
        "premium illustrated storybook back cover, vibrant color harmony, atmospheric polish",
        "emotionally elevated and timeless, book-quality illustration",
        cleaned_back_raw.rstrip(". "),
        suffix or ""
    ]
    final_back_prompt = ", ".join(p for p in parts if p)

    
    # Ensure NO text is generated in the background image
    if final_back_prompt:
        final_back_prompt += ", extremely clean background, absolute NO text, no letters, no words, no signage, no watermark, no logos"

    return blurb, final_back_prompt


# ── Pydantic Models ───────────────────────────────────────────────────────────

class CoverPageIn(BaseModel):
    page: int
    text: str
    prompt: Optional[str] = None

class CoverBackRequest(BaseModel):
    user_id: Optional[str] = None
    pages: List[CoverPageIn]
    genre: str = "Family"
    orientation: str = "Portrait"
    story_title: Optional[str] = None
    art_styles: Optional[str] = None
    character_names: List[str] = Field(default_factory=list)
    qr_url: Optional[str] = None

class CoverPageResponsePage(BaseModel):
    cover_prompt: Optional[str] = None
    cover_image_base64: Optional[str] = None
    error: Optional[str] = None

class CoverPageResponse(BaseModel):
    pages: List[CoverPageResponsePage]
    title_used: Optional[str] = None
    art_style_used: Optional[str] = None
    message: Optional[str] = None

class BackPageResponsePage(BaseModel):
    back_blurb: Optional[str] = None
    back_prompt: Optional[str] = None
    back_image_base64: Optional[str] = None
    error: Optional[str] = None

class BackPageResponse(BaseModel):
    pages: List[BackPageResponsePage]
    art_style_used: Optional[str] = None
    message: Optional[str] = None

class CoverBackResponsePage(BaseModel):
    cover_prompt: Optional[str] = None
    cover_image_base64: Optional[str] = None
    back_blurb: Optional[str] = None
    back_prompt: Optional[str] = None
    back_image_base64: Optional[str] = None
    error: Optional[str] = None

class CoverBackResponse(BaseModel):
    pages: List[CoverBackResponsePage]
    title_used: Optional[str] = None
    art_style_used: Optional[str] = None

# ── Internal Page Generators ──────────────────────────────────────────────────

async def _generate_cover_page(
    req: CoverBackRequest,
    full_story_text: str,
    title_used: str,
    cover_style_text: str,
    user_id: str,
    embed_title_in_image: bool = False,
) -> CoverPageResponsePage:
    try:
        cover_prompt_raw = await _generate_cover_prompt(
            full_story_text=full_story_text,
            character_names=req.character_names,
            genre=req.genre or "Family",
            story_title=title_used if embed_title_in_image else "",
            cover_style_text=cover_style_text,
        )
        # CLEAN PROMPT: Remove '@' from any name not in character_names.
        cover_prompt_cleaned = clean_unregistered_anchors(cover_prompt_raw, req.character_names)
        
        cover_prompt_final = _build_final_cover_prompt(
            cover_prompt_raw=cover_prompt_cleaned,
            cover_style_text=cover_style_text,
            character_names=req.character_names,
            story_title=title_used,
        )
        cover_b64 = await _runpod_nanobanana_generate(cover_prompt_final, user_id, req.orientation, fallback_characters=req.character_names)
        return CoverPageResponsePage(cover_prompt=cover_prompt_final, cover_image_base64=cover_b64)
    except Exception as e:
        logger.exception("Cover generation failed")
        return CoverPageResponsePage(error=str(e))


async def _generate_back_page(
    req: CoverBackRequest,
    full_story_text: str,
    cover_style_text: str,
    user_id: str,
) -> BackPageResponsePage:
    try:
        back_blurb, back_prompt = await _generate_back_blurb_and_prompt(
            full_story_text=full_story_text,
            genre=req.genre or "Family",
            character_names=req.character_names,
            cover_style_text=cover_style_text,
        )
        # CLEAN PROMPT: Remove '@' from any name not in character_names.
        back_prompt_cleaned = clean_unregistered_anchors(back_prompt, req.character_names)
        
        raw_b64 = await _runpod_nanobanana_generate(back_prompt_cleaned, user_id, req.orientation, fallback_characters=req.character_names)

        def _sync_final_touches():
            img = Image.open(BytesIO(base64.b64decode(raw_b64))).convert("RGBA")
            return img
        
        img = await asyncio.to_thread(_sync_final_touches)
        img = await _add_backpage_branding(img, req.orientation)
        img = await _add_backpage_qr(img, req.qr_url, req.orientation)
        
        def _sync_save(img_obj):
            img_obj = img_obj.convert("RGB")
            buf = BytesIO()
            img_obj.save(buf, format="PNG")
            return base64.b64encode(buf.getvalue()).decode("utf-8")
        
        back_b64 = await asyncio.to_thread(_sync_save, img)
        return BackPageResponsePage(back_blurb=back_blurb, back_prompt=back_prompt, back_image_base64=back_b64)
    except Exception as e:
        logger.exception("Back cover generation failed")
        return BackPageResponsePage(error=str(e))


# ── Shared Context Preparation ────────────────────────────────────────────────

async def _prepare_context(req: CoverBackRequest, endpoint: str) -> Tuple[str, str, str]:
    if not req.pages:
        raise HTTPException(status_code=400, detail="pages field is required.")
    pages_sorted = sorted(req.pages, key=lambda p: p.page)
    full_story_text = "\n\n".join(p.text for p in pages_sorted if p.text)

    # Use art_styles if provided, otherwise default to hyperrealistic.
    style_name = req.art_styles or "hyperrealistic"
    art_style_instructions = await _get_art_style_instructions(style_name)
    
    return full_story_text, style_name, art_style_instructions


# ── API Endpoints ─────────────────────────────────────────────────────────────

@router.post("/generate-cover", response_model=CoverPageResponse)
async def coverback_generate_cover(req: CoverBackRequest):
    logger.info("CoverBack generate-cover | genre=%s", req.genre)
    full_story_text, preset_key, cover_style_text = await _prepare_context(req, "/coverback/generate-cover")
    
    raw_title = (req.story_title or "").strip()
    # If the user provided a title (even "string"), keep it. Only auto-generate if empty.
    title_used = raw_title or await _auto_generate_title(full_story_text, req.genre or "Family")

    try:
        # Only embed the title on the cover image if the user provided a non-placeholder title
        embed = bool(raw_title) and raw_title.lower() != "string"
        page_out = await _generate_cover_page(
            req, full_story_text, title_used, cover_style_text, req.user_id,
            embed_title_in_image=embed
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Cover generation failed: {exc}")

    return CoverPageResponse(pages=[page_out], title_used=title_used, art_style_used=preset_key, message="Cover generated.")


@router.post("/generate-back", response_model=BackPageResponse)
async def coverback_generate_back(req: CoverBackRequest):
    logger.info("CoverBack generate-back | genre=%s", req.genre)
    full_story_text, preset_key, cover_style_text = await _prepare_context(req, "/coverback/generate-back")
    try:
        page_out = await _generate_back_page(req, full_story_text, cover_style_text, req.user_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Back generation failed: {exc}")

    return BackPageResponse(pages=[page_out], art_style_used=preset_key, message="Back generated.")


@router.post("/generate", response_model=CoverBackResponse)
async def coverback_generate(req: CoverBackRequest):
    logger.info("CoverBack generate | genre=%s", req.genre)
    full_story_text, preset_key, cover_style_text = await _prepare_context(req, "/coverback/generate")
    
    raw_title = (req.story_title or "").strip()
    # Keep "string" if provided, only auto-generate if empty.
    title_used = raw_title or await _auto_generate_title(full_story_text, req.genre or "Family")

    embed = bool(raw_title) and raw_title.lower() != "string"
    cover_task = _generate_cover_page(
        req, full_story_text, title_used, cover_style_text, req.user_id,
        embed_title_in_image=embed
    )
    back_task = _generate_back_page(req, full_story_text, cover_style_text, req.user_id)
    results = await asyncio.gather(cover_task, back_task, return_exceptions=True)
    cover_page, back_page = results
    if isinstance(cover_page, Exception):
        logger.exception("Cover page generation failed: %s", cover_page)
        raise HTTPException(status_code=503, detail=f"Cover generation failed: {cover_page}")
    if isinstance(back_page, Exception):
        logger.exception("Back page generation failed: %s", back_page)
        raise HTTPException(status_code=503, detail=f"Back cover generation failed: {back_page}")

    errors = "; ".join(filter(None, [cover_page.error, back_page.error]))
    return CoverBackResponse(
        pages=[CoverBackResponsePage(
            cover_prompt=cover_page.cover_prompt,
            cover_image_base64=cover_page.cover_image_base64,
            back_blurb=back_page.back_blurb,
            back_prompt=back_page.back_prompt,
            back_image_base64=back_page.back_image_base64,
            error=errors or None,
        )],
        title_used=title_used,
        art_style_used=preset_key,
    )
