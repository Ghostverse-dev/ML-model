"""
characters/attire_detector.py

Detects whether a character's uploaded image shows religious, cultural,
or professional attire that must be preserved verbatim in every generated
book image.

Uses the same STORY_MODEL (via OpenRouter) as the rest of the pipeline,
which is vision-capable (e.g. gpt-4o / gpt-4o-mini). The detection uses
three progressively more aggressive prompt passes to ensure no protected
attire is missed.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from typing import TypedDict

from core.config import settings
from core.llm import call_llm
from core.db import render_prompt, PromptKeys

logger = logging.getLogger("storybook_api.attire_detector")

# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------

class AttireResult(TypedDict):
    is_protected: bool
    attire_type: str          # e.g. "Catholic nun habit", "Military uniform"
    descriptor: str           # precise clothing description injected into prompt


# ---------------------------------------------------------------------------
# Protected attire categories
# ---------------------------------------------------------------------------
# INCLUDED:  Strictly religious garments + uniforms/formal professional attire.
# EXCLUDED:  Casual national dress like saree, kimono — those can change with
#            scene context as the user specified.

_SYSTEM_PROMPT = """\
You are a clothing and attire recognition expert. \
Analyse the image and determine whether the person is wearing \
PROTECTED ATTIRE that must NEVER be changed in AI-generated illustrations.

PROTECTED ATTIRE includes (not exhaustive):
- Religious habits and vestments: nun's habit/coif, monk/friar robes, \
priestly cassock, bishop/cardinal robes, deacon stole
- Islamic religious dress: hijab, niqab, full burqa, abaya
- Sikh religious dress: dastar (turban), bana
- Jewish religious dress: kippah, hasidic kaftan, tallit
- Hindu/Buddhist religious dress: saffron robes, monk robes, dhoti \
(worn in a clearly religious context)
- Military uniforms (any country): full uniform with insignia/rank badges, \
camouflage fatigues, dress uniform
- Police, firefighter, paramedic, nurse, doctor uniforms with \
clearly identifiable insignia

NOT protected (can change per scene):
- Saree, kimono, kurta, hanbok, or other traditional garments when worn \
casually (not as formal religious/ceremonial attire)
- Business suits, casual wear, school uniforms

Respond with ONLY a valid JSON object — no markdown, no explanation. \
Use this exact schema:
{
  "is_protected": true | false,
  "attire_type": "<short label, e.g. Catholic nun habit>",
  "descriptor": "<precise, detailed clothing description for image generation, \
including garment names, colours, accessories, head coverings>"
}

If is_protected is false, set attire_type and descriptor to empty strings "".
"""

_USER_PROMPT_BASE = "Examine this image carefully and identify the attire."

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _image_bytes_to_data_uri(image_bytes: bytes, content_type: str = "image/jpeg") -> str:
    b64 = base64.b64encode(image_bytes).decode("utf-8")
    return f"data:{content_type};base64,{b64}"


def _build_vision_messages(data_uri: str, system: str, user_base: str, extra_hint: str = "") -> list[dict]:
    user_text = user_base
    if extra_hint:
        user_text = f"{extra_hint}\n\n{user_text}"
    return [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {"url": data_uri, "detail": "high"},
                },
                {"type": "text", "text": user_text},
            ],
        },
    ]


_JSON_BLOCK_RE = re.compile(r"\{.*?\}", re.DOTALL)


def _parse_attire_json(raw: str) -> AttireResult | None:
    """
    Try to extract an AttireResult dict from the raw LLM text.
    Handles both clean JSON and JSON embedded in markdown fences.
    """
    # Strip markdown fences if present
    cleaned = re.sub(r"```(?:json)?", "", raw).strip()

    # Try direct parse first
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict) and "is_protected" in data:
            return AttireResult(
                is_protected=bool(data.get("is_protected", False)),
                attire_type=str(data.get("attire_type", "") or ""),
                descriptor=str(data.get("descriptor", "") or ""),
            )
    except json.JSONDecodeError:
        pass

    # Fallback: find the first JSON blob in the text
    match = _JSON_BLOCK_RE.search(cleaned)
    if match:
        try:
            data = json.loads(match.group())
            if isinstance(data, dict) and "is_protected" in data:
                return AttireResult(
                    is_protected=bool(data.get("is_protected", False)),
                    attire_type=str(data.get("attire_type", "") or ""),
                    descriptor=str(data.get("descriptor", "") or ""),
                )
        except json.JSONDecodeError:
            pass

    return None


# ---------------------------------------------------------------------------
# Progressively stronger detection passes
# ---------------------------------------------------------------------------

_PASS_HINTS = [
    # Pass 1 — neutral
    "",
    # Pass 2 — nudge the model to look harder
    (
        "IMPORTANT: Look extremely carefully at the head covering, garment style, "
        "and any religious symbols or insignia before deciding."
    ),
    # Pass 3 — last resort, maximum emphasis
    (
        "CRITICAL FINAL CHECK: You MUST detect religious habits, military uniforms, "
        "and full Islamic veiling such as hijab, niqab, or burqa. "
        "Do NOT return false negatives. If there is ANY doubt, mark it as protected."
    ),
]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def detect_character_attire(image_bytes: bytes) -> AttireResult:
    """
    Analyse *image_bytes* and return an AttireResult.

    Three detection passes are attempted with increasingly emphatic prompts.
    On every pass the model is asked four times (via call_llm retries).
    If all passes fail to return parseable JSON the function returns a safe
    default of is_protected=False so the upload is never blocked.
    """
    model = settings.STORY_MODEL

    # Detect MIME type heuristically from magic bytes
    content_type = "image/jpeg"
    if image_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        content_type = "image/png"
    elif image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        content_type = "image/webp"

    data_uri = _image_bytes_to_data_uri(image_bytes, content_type)

    system_prompt = await render_prompt(PromptKeys.ATTIRE_DETECTOR_SYSTEM, fallback_content=_SYSTEM_PROMPT)
    user_prompt   = await render_prompt(PromptKeys.ATTIRE_DETECTOR_USER,   fallback_content=_USER_PROMPT_BASE)

    for pass_num, hint in enumerate(_PASS_HINTS, start=1):
        messages = _build_vision_messages(data_uri, system_prompt, user_prompt, hint)
        try:
            resp = await call_llm(
                model=model,
                messages=messages,
                temperature=0.0,   # deterministic — we want consistent detection
                timeout=60,
                purpose=f"detect_attire_pass{pass_num}",
                max_retries=4,
            )
            raw = (resp.choices[0].message.content or "").strip()
            result = _parse_attire_json(raw)
            if result is not None:
                logger.info(
                    "[ATTIRE_DETECT] pass=%d is_protected=%s attire_type=%r",
                    pass_num,
                    result["is_protected"],
                    result["attire_type"],
                )
                return result
            else:
                logger.warning(
                    "[ATTIRE_DETECT] pass=%d failed to parse JSON. raw=%r",
                    pass_num,
                    raw[:300],
                )
        except Exception as exc:
            logger.warning(
                "[ATTIRE_DETECT] pass=%d exception: %s",
                pass_num,
                exc,
            )

    # All passes exhausted — safe fallback
    logger.error(
        "[ATTIRE_DETECT] All %d passes failed. Defaulting to is_protected=False.",
        len(_PASS_HINTS),
    )
    return AttireResult(is_protected=False, attire_type="", descriptor="")
