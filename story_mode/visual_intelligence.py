"""
Story Visual Intelligence (Quick Mode + Bedtime Mode)
──────────────────────────────────────────────────────
Decides HOW image generation should behave for a story — not what to generate.

Pipeline position: story text + image_prompt (from generate_story_pages() /
generate_bedtime_story_pages()) → [Visual Intelligence] → enriched image_prompt →
parallel page-image generation (generate_page_image()).

Mirrors story/visual_intelligence.py — same feature, ported into story_mode's own
self-contained conventions (its own prompt/settings system, its own direct httpx
OpenRouter calls matching story_mode/story.py's existing call style) rather than
cross-importing from the story/ package, consistent with how story_mode/ already
keeps its own independent config, prompts, and image pipeline.

Gated by core.config.settings.VISUAL_INTELLIGENCE_ENABLED — the same global switch
used by story/'s visual intelligence layer, so both pipelines share one kill switch.
"""
import json

import httpx
import orjson

from story_mode.config import settings
from core.config import settings as core_settings
from utils.text_utils import extract_json_from_text

# ──────────────────────────────────────────────────────────────────────────────
# CONSTANTS
# ──────────────────────────────────────────────────────────────────────────────

SUBJECT_TYPES = [
    "person",
    "celebrity",
    "fictional_character",
    "brand",
    "memory",
    "event",
    "place",
    "organization",
    "abstract",
]

STORY_INTENTS = [
    "tribute",
    "keepsake",
    "fanfiction",
    "advertisement",
    "memorial",
    "campaign",
    "celebration",
    "transformation",
    "documentary",
]

VISUAL_BEHAVIORS = [
    "MEMORY_RECREATION",
    "EMOTIONAL_TRIBUTE",
    "FANDOM_WORLD",
    "BRAND_CAMPAIGN",
    "DOCUMENTARY",
    "SYMBOLIC_STORY",
    "EVENT_RECONSTRUCTION",
]

# Per-behavior rules used to annotate scene prompts
BEHAVIOR_RULES: dict[str, dict] = {
    "MEMORY_RECREATION": {
        "goal":       "Retell real personal moments as warm illustrated scenes.",
        "scene_note": "Depict the real personal moment as a fully illustrated scene in the story's chosen art style — keep each person's face clearly recognisable, but always painted/illustrated, never a photograph or photographic reproduction of the uploaded reference. Do not copy the reference photo's lighting, pose, or framing as if it were the scene; build a new illustrated composition for the moment.",
    },
    "EMOTIONAL_TRIBUTE": {
        "goal":       "Honour what the subject represented, with the character still clearly present.",
        "scene_note": "Layer in symbolic objects and meaningful environment around the character — metaphor deepens the moment, it never replaces or obscures showing them clearly.",
    },
    "FANDOM_WORLD": {
        "goal":       "Create the images fans expect — subject as cinematic hero.",
        "scene_note": "Subject is the hero — iconic visual language, cinematic energy, recognisable aesthetics.",
    },
    "BRAND_CAMPAIGN": {
        "goal":       "Brand integrated naturally into every image.",
        "scene_note": "Brand appears through products, clothing, environment, usage — never logo spam.",
    },
    "DOCUMENTARY": {
        "goal":       "Grounded, truthful storytelling — illustrated, not photographed.",
        "scene_note": "Candid body language and an unposed, truthful moment — fully rendered in the story's chosen illustration art style, never literal photographic realism.",
    },
    "SYMBOLIC_STORY": {
        "goal":       "Emotional resonance through metaphor, layered around the characters.",
        "scene_note": "Symbolic objects and emotional atmosphere enrich the scene around the characters — metaphor supports them, it never replaces or obscures them.",
    },
    "EVENT_RECONSTRUCTION": {
        "goal":       "Capture the atmosphere and energy of the event, characters clearly visible throughout.",
        "scene_note": "Capture the event's atmosphere, energy, and colour — while every named character stays clearly visible and recognisable, never lost in the crowd.",
    },
}


# ──────────────────────────────────────────────────────────────────────────────
# CORE ANALYSIS FUNCTION
# ──────────────────────────────────────────────────────────────────────────────

async def analyze(
    story_identity: dict,
    story_text: str,
    gist: str,
    num_uploaded_images: int,
    model: str | None = None,
) -> dict:
    """
    Classify visual_behavior and build a per-page visual plan for a finished
    Quick/Bedtime story.

    Fails open: returns {} if disabled (core.config.settings.VISUAL_INTELLIGENCE_ENABLED)
    or if anything goes wrong — callers treat {} exactly like "no signal available"
    and must never let a classification failure block story generation.
    """
    if not core_settings.VISUAL_INTELLIGENCE_ENABLED:
        return {}

    image_markers = [f"<image_{i + 1}_provided>" for i in range(max(0, num_uploaded_images))]
    payload = {
        "story_identity": story_identity or {},
        "story": (story_text or "")[:3000],
        "story_source": {"gist": gist or ""},
        "uploaded_images": image_markers,
    }

    headers = {
        "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://ghost.app",
        "X-Title": "Ghost Visual Intelligence",
    }
    body = {
        "model": model or settings.CHIP_MODEL,
        "messages": [
            {"role": "system", "content": settings.PROMPT_STORY_VISUAL_INTELLIGENCE},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        "temperature": 0.3,
        "max_tokens": 2000,
    }

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(settings.OPENROUTER_URL, headers=headers, json=body)
        resp.raise_for_status()
        resp_data = orjson.loads(resp.content)
        raw = resp_data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
        result = extract_json_from_text(raw) or {}
        behavior = result.get("visual_behavior", "")
        result["_rules"] = BEHAVIOR_RULES.get(behavior, {})
        print(f"[VisualIntel] behavior={behavior!r} pages={len(result.get('pages', []))}")
        return result
    except Exception as e:
        print(f"[VisualIntel] analysis failed, continuing without it: {e}")
        return {}


# ──────────────────────────────────────────────────────────────────────────────
# PROMPT INJECTION HELPERS
# ──────────────────────────────────────────────────────────────────────────────

def build_behavior_note(visual_behavior: str, visual_plan: dict | None = None) -> str:
    """Returns a note explaining the overall visual strategy for this story."""
    rule = BEHAVIOR_RULES.get(visual_behavior or "", {})
    if not rule:
        return ""
    note = f"Visual behavior: {visual_behavior}. {rule.get('scene_note', '')}\n"
    note += (
        "This is supplementary mood guidance ONLY. The story's chosen illustration art "
        "style ALWAYS wins: every page must be a fully illustrated/painted artwork in that "
        "exact style — never photographic, never a realistic photo, never a reproduction of "
        "an uploaded reference image. This guidance must never change a tagged character's "
        "face or identity, never reduce them below clearly recognisable, and never override "
        "or soften the chosen art style.\n"
    )
    return note


def build_page_scene_hints(visual_page_plan: dict | None) -> str:
    """
    Returns a compact hint string for a single page's visual plan.
    Format: [visual cues: focus=..., camera=..., emotion=..., subject=...]
    """
    if not visual_page_plan:
        return ""
    vp    = visual_page_plan
    parts = []
    if vp.get("visual_focus"):    parts.append(f"focus={vp['visual_focus']}")
    if vp.get("camera_feel"):     parts.append(f"camera={vp['camera_feel']}")
    if vp.get("emotion"):         parts.append(f"emotion={vp['emotion']}")
    # NOTE: the free-form `style` cue is deliberately NOT injected — it is the one
    # channel that can leak a rendering-medium token (e.g. "candid photo") that fights
    # the story's fixed illustration art style. composition/mood is covered by the
    # focus/camera/emotion cues above plus the global ART STYLE MANDATE.
    presence = vp.get("subject_presence")
    if presence:                  parts.append(f"subject={presence}")
    return f"  [visual cues: {', '.join(parts)}]" if parts else ""


def index_pages(visual_plan: dict) -> dict:
    """Convert visual_plan['pages'] list into {page_number: page_dict} for O(1) lookup."""
    result = {}
    for pg in (visual_plan or {}).get("pages", []):
        num = pg.get("page")
        if num is not None:
            result[int(num)] = pg
    return result
