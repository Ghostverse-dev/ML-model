"""
utils.py — Shared helpers: JSON extraction, OpenRouter chip API caller, PIL↔base64 conversions.
No Gradio dependency.
"""

from __future__ import annotations
import re
import io
import base64
import json
import traceback

import requests
from PIL import Image

from story_mode.config import settings


# ─────────────────────────────────────────────────────────────────────────────
# JSON EXTRACTION
# ─────────────────────────────────────────────────────────────────────────────

def _extract_json_array(raw: str) -> list:
    """Robustly extract a JSON array from a string that may have surrounding text or markdown."""
    # Strip markdown fences
    if "```" in raw:
        parts = raw.split("```")
        for part in parts[1:]:
            candidate = part.lstrip("json").strip()
            try:
                result = json.loads(candidate)
                if isinstance(result, list):
                    return result
            except Exception:
                pass

    # Try direct parse
    stripped = raw.strip()
    try:
        result = json.loads(stripped)
        if isinstance(result, list):
            return result
    except Exception:
        pass

    # Find the outermost [...] block (handles prose wrapping)
    # Use greedy match from the first '[' to the last ']' to capture all items
    start = stripped.find('[')
    end = stripped.rfind(']')
    if start != -1 and end != -1 and end > start:
        match_str = stripped[start:end + 1]
    else:
        match_str = None
    if match_str:
        try:
            result = json.loads(match_str)
            if isinstance(result, list):
                return result
        except Exception:
            pass

    return []


# ─────────────────────────────────────────────────────────────────────────────
# OPENROUTER CHIP API CALLER
# ─────────────────────────────────────────────────────────────────────────────

async def _call_chip_api(system_prompt: str, user_prompt: str, n: int = 6) -> list[str]:
    """Call OpenRouter GPT-4o-mini and return a list of chip strings."""
    import orjson
    from core.http_client import get_http_client
    
    # Append count instruction directly so MongoDB-stored prompts can never override it
    enforced_system = (
        system_prompt.rstrip()
        + f"\n\nCRITICAL: You MUST return a JSON array of EXACTLY {n} strings. "
        "No more, no less. No prose, no markdown fences, no explanation. "
        "ONLY the JSON array."
    )
    headers = {
        "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://ghost.app",
        "X-Title": "Ghost Chip Gen",
    }
    payload = {
        "model": settings.CHIP_MODEL,
        "messages": [
            {"role": "system", "content": enforced_system},
            {"role": "user",   "content": user_prompt},
        ],
        "temperature": 0.92,
        "max_tokens": 1200,
    }
    try:
        client = await get_http_client()
        resp = await client.post(settings.OPENROUTER_URL, headers=headers, json=payload, timeout=25.0)
        # Detect HTML error page before attempting JSON decode
        ct = resp.headers.get("content-type", "")
        if "text/html" in ct or resp.text.lstrip().startswith("<"):
            print(f"[Chip API] HTML response (HTTP {resp.status_code}): {resp.text[:200]}")
            return []
        resp.raise_for_status()
        
        # Use orjson for faster parsing
        resp_data = orjson.loads(resp.content)
        raw = resp_data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
        
        print(f"[Chip API] Raw response ({len(raw)} chars): {raw[:400]}")
        chips = _extract_json_array(raw)
        print(f"[Chip API] Parsed {len(chips)} chips (requested n={n}): {chips}")
        if chips:
            result = [str(c).strip() for c in chips[:n] if str(c).strip()]
            print(f"[Chip API] Returning {len(result)} chips")
            return result
        print(f"[Chip API] No array found in raw response above.")
    except Exception as e:
        print(f"[Chip API] Error: {e}")
        traceback.print_exc()
    return []


# ─────────────────────────────────────────────────────────────────────────────
# PIL ↔ BASE64 HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def pil_to_b64(img: Image.Image, quality: int = 85, max_size: tuple[int,int] | None = None) -> str:
    """Convert a PIL image to a base64-encoded JPEG string."""
    copy = img.convert("RGB")
    if max_size:
        copy.thumbnail(max_size, Image.LANCZOS)
    buf = io.BytesIO()
    copy.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode()


def b64_to_pil(b64_str: str) -> Image.Image:
    """Convert a base64 JPEG string (with or without data URL prefix) to a PIL Image."""
    if "," in b64_str:
        b64_str = b64_str.split(",", 1)[1]
    return Image.open(io.BytesIO(base64.b64decode(b64_str))).convert("RGB")


def pil_to_data_url(img: Image.Image | None, max_size: tuple[int,int] = (160, 220)) -> str:
    """Convert a PIL image to a base64 data URL for HTML embedding."""
    if img is None:
        return ""
    copy = img.copy()
    copy.thumbnail(max_size, Image.LANCZOS)
    buf = io.BytesIO()
    copy.save(buf, format="JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
