"""
Story Visual Intelligence
─────────────────────────
Decides HOW image generation should behave for a story — not what to generate.

Pipeline position: story text (final) → [Visual Intelligence] → image prompts (cinematographer)

Ported from the reference Story_agent implementation (story_visual_intelligence.py).
Adapted for this codebase:
  - analyze() is async and calls core.llm.call_llm directly — the reference's
    asyncio.run(...) wrapper would raise inside FastAPI's already-running event loop.
  - No injected call_openrouter_fn/extract_json_fn — this module can import
    core.llm.call_llm and utils.text_utils.extract_json_from_text directly without
    the circular-import concerns the standalone reference script had.
  - Gated by settings.VISUAL_INTELLIGENCE_ENABLED (default off) so the whole feature
    can be killed instantly without a deploy. Disabled/failed analysis both resolve
    to {} — callers never need to special-case "off" vs "errored".
"""
import json
import logging

from core.config import settings
from core.db import render_prompt, PromptKeys
from core.llm import call_llm
from utils.text_utils import extract_json_from_text

logger = logging.getLogger("storybook_api")

# ──────────────────────────────────────────────────────────────────────────────
# CONSTANTS
# ──────────────────────────────────────────────────────────────────────────────

SUBJECT_TYPES = [
    "person",
    "celebrity",
    "fictional_character",
    "brand",
    "location_brand",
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
        "goal":             "Recreate real personal moments exactly as they happened.",
        "scene_note":       "Prioritise recreating real personal moments — preserve faces, places, gestures the subject would recognise.",
        "presence":         {"subject_visibility": 0.9, "brand_visibility": 0.0, "environment_weight": 0.5},
        "image_rules": [
            "Uploaded reference photos are primary — preserve faces and relationships.",
            "Memory details take precedence over artistic interpretation.",
            "Scenes feel like photographs brought to life.",
        ],
    },
    "EMOTIONAL_TRIBUTE": {
        "goal":             "Honour what the subject represented, with the character still clearly present.",
        "scene_note":       "Layer in symbolic objects and meaningful environment around the character — metaphor deepens the moment, it never replaces or obscures showing them clearly.",
        "presence":         {"subject_visibility": 0.6, "brand_visibility": 0.0, "environment_weight": 0.6},
        "image_rules": [
            "Metaphor and symbolic imagery layered around the character, never replacing their likeness.",
            "Environment carries extra emotional weight, in addition to the character — not instead of them.",
            "Subject stays clearly visible and recognisable on every page.",
        ],
    },
    "FANDOM_WORLD": {
        "goal":             "Create the images fans expect — subject as cinematic hero.",
        "scene_note":       "Subject is the hero — iconic visual language fans expect, cinematic energy, recognisable aesthetics.",
        "presence":         {"subject_visibility": 0.9, "brand_visibility": 0.0, "environment_weight": 0.4},
        "image_rules": [
            "Subject dominates every frame — subject_visibility 0.8–1.0.",
            "Iconic visual language of the franchise/fandom.",
            "Cinematic composition — dramatic lighting, hero framing.",
            "Images should feel: 'What fans imagine'.",
        ],
    },
    "BRAND_CAMPAIGN": {
        "goal":             "Brand integrated naturally into every image.",
        "scene_note":       "Brand appears through products, clothing, environment, usage — never logo spam.",
        "presence":         {"subject_visibility": 0.6, "brand_visibility": 0.85, "environment_weight": 0.6},
        "image_rules": [
            "Brand_visibility 0.7–1.0 — present but integrated.",
            "Products, clothing, usage context, campaign feeling.",
            "No explicit logos — brand through aesthetics and product use.",
            "Scenes feel like aspirational campaign imagery.",
        ],
    },
    "DOCUMENTARY": {
        "goal":             "Grounded, truthful storytelling — illustrated, not photographed.",
        "scene_note":       "Candid body language and an unposed, truthful moment — fully rendered in the story's chosen illustration art style, never literal photographic realism.",
        "presence":         {"subject_visibility": 0.7, "brand_visibility": 0.0, "environment_weight": 0.7},
        "image_rules": [
            "Candid, unposed framing — observer perspective.",
            "Specific, real-feeling details — nothing idealised.",
            "Always rendered in the chosen illustration art style, never photographic.",
        ],
    },
    "SYMBOLIC_STORY": {
        "goal":             "Emotional resonance through metaphor, layered around the characters.",
        "scene_note":       "Symbolic objects and emotional atmosphere enrich the scene around the characters — metaphor supports them, it never replaces or obscures them.",
        "presence":         {"subject_visibility": 0.5, "brand_visibility": 0.0, "environment_weight": 0.7},
        "image_rules": [
            "Symbolic objects carry meaning — e.g. empty chair, open door, falling leaves.",
            "Colour palette and composition carry mood, but the character stays recognisable.",
            "Emotion is expressed through environment in addition to the character, not instead of them.",
        ],
    },
    "EVENT_RECONSTRUCTION": {
        "goal":             "Capture the atmosphere and energy of the event, characters clearly visible throughout.",
        "scene_note":       "Capture the event's atmosphere, energy, and colour — while every named character stays clearly visible and recognisable, never lost in the crowd.",
        "presence":         {"subject_visibility": 0.7, "brand_visibility": 0.0, "environment_weight": 0.7},
        "image_rules": [
            "Wide establishing shots — crowd and venue presence — with named characters still clearly identifiable.",
            "Energy and atmosphere bring the event to life, but never at the cost of individual likeness.",
            "Event-specific visual details: decorations, banners, light, crowd.",
        ],
    },
}


# ──────────────────────────────────────────────────────────────────────────────
# SYSTEM PROMPT — DB-overridable via PromptKeys.STORY_VISUAL_INTELLIGENCE
# ──────────────────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are Story Visual Intelligence.

Your responsibility is to decide how image generation behaves.

You NEVER generate story.
You NEVER generate final prompts.
You decide visual behavior.

────────────────────────
INPUT
────────────────────────

{
  "story_identity": {
    "mode": "",
    "subject": "",
    "relationship": "",
    "tone": []
  },
  "story": "",
  "story_source": { "gist": "" },
  "uploaded_images": []
}

────────────────────────
STEP 1 — DETECT SUBJECT
────────────────────────

Infer subject_type:
  person | celebrity | fictional_character | brand | location_brand | memory | event | place | organization | abstract

  IMPORTANT — location_brand detection:
  Use location_brand when the subject is a named establishment that trades under a brand identity:
    - Restaurants, cafes, bakeries, bars, cloud kitchens, food brands
    - Hotels, resorts, boutique stays, serviced apartments
    - Spas, wellness centres, experience venues
    - Any named hospitality or F&B business
  Examples: "Nobu", "The Leela", "Taj Hotel", "Noma", "Blue Tokai", "ITC Hotels", "Six Senses"
  Do NOT classify these as plain "place" — they have brand identity that must drive visuals.

Determine story_intent:
  tribute | keepsake | fanfiction | advertisement | memorial | campaign | celebration | transformation | documentary

────────────────────────
STEP 2 — CHOOSE VISUAL BEHAVIOR
────────────────────────

Choose ONE visual_behavior:
  MEMORY_RECREATION | EMOTIONAL_TRIBUTE | FANDOM_WORLD | BRAND_CAMPAIGN | DOCUMENTARY | SYMBOLIC_STORY | EVENT_RECONSTRUCTION

Decision logic:

  uploaded_images present + real people → ALWAYS MEMORY_RECREATION, even when the story
    is about a trip, event, or celebration. A trip story with real uploaded photos is
    still MEMORY_RECREATION, not EVENT_RECONSTRUCTION — this rule overrides every rule below.
  celebrity/fictional subject + fanfic/tribute → prefer FANDOM_WORLD or EMOTIONAL_TRIBUTE
  brand subject + campaign/advertisement intent → BRAND_CAMPAIGN
  location_brand subject (restaurant/hotel/resort/cafe/spa) → BRAND_CAMPAIGN (always)
  real personal memories + keepsake/memorial intent → MEMORY_RECREATION or EMOTIONAL_TRIBUTE
  event/trip/graduation with NO uploaded reference photos → EVENT_RECONSTRUCTION
  abstract/poetic/transformation → SYMBOLIC_STORY
  factual/documentary mode → DOCUMENTARY

────────────────────────
NON-NEGOTIABLE CONSTRAINTS — apply no matter which visual_behavior you choose
────────────────────────

- Every uploaded/named character must stay clearly visible, in-frame, and matching their
  reference photo on every page they appear in. No visual_behavior may shrink them into
  "crowd," blur their face, or replace them with a symbolic object instead of showing them.
- The story's illustration art style (e.g. Anime, Watercolour, Cinematic) is fixed by the
  user and is never yours to change. NEVER write "photorealistic," "natural light
  photography," "shot on film," "candid photograph," or similar — these describe a
  different rendering medium than the chosen art style and must not appear anywhere in
  visual_focus, camera_feel, emotion, or style.
- "visual_focus", "camera_feel", "emotion", and "style" describe composition, mood,
  energy, and storytelling emphasis ONLY — never a rendering medium, and never an
  instruction to obscure, blur, or de-emphasise a named character.

────────────────────────
STEP 3 — IMAGE RULES BY BEHAVIOR
────────────────────────

A) FANDOM_WORLD
   Goal: images fans expect — subject is hero
   Rules:
   - iconic visual language, recognisable aesthetics, cinematic composition, fan-energy
   - subject_visibility = 0.8–1.0
   - images feel: "What fans imagine"
   Examples: actors, anime, movie/game universes

B) BRAND_CAMPAIGN
   Goal: brand present in every image — integrated, not forced
   Rules:
   - FIRST extract the brand's specific DNA:
       hero_products: 3-5 signature items by exact name
         - Product brands: "MacBook Pro", "iPhone 15 Pro", "AirPods Max"
         - Location brands: signature dishes, rooms, drinks, experiences (e.g. "truffle risotto", "infinity pool suite", "signature cocktail")
       iconic_environments: 2-3 specific places associated with the brand
         - Product brands: "Apple Store", "glass-and-wood workspace"
         - Location brands: the actual spaces — "rooftop terrace", "candlelit dining room", "marble lobby"
       brand_palette: 2-3 dominant brand colours (e.g. "space grey", "warm ivory and gold", "deep teal")
       brand_feeling: one sentence capturing the brand's visual identity
   - Each page MUST list 2-3 specific brand_elements drawn from the hero_products/environments
   - brand_visibility = 0.7–1.0 per page
   - NO logo spam — brand through product/environment presence and aesthetic
   - FINAL CHECK: would replacing this brand name break the visuals? If NO → too generic, add specific elements
   Examples — Product brands:
     Apple → MacBook Pro screen glow, iPhone notification, AirPods, glass Apple Store interior
     Nike → Air Max trainers, Dri-FIT jersey, running track, Swoosh on gear
     Coca-Cola → glass bottle condensation, red cooler, ice clinking, summer gathering
     LEGO → colourful brick pile, minifigure, building hands, instruction booklet
   Examples — Location brands (restaurants / hotels / resorts / cafes):
     Nobu → black cod miso plating, sake glass, dark wood interior, soft lantern light
     Taj Hotel → grand marble lobby, ornate archway, gold and ivory palette, white-gloved service
     The Leela → pool with garden reflection, colonial courtyard, warm terracotta and gold tones
     Blue Tokai Coffee → single-origin coffee bags, pour-over station, natural light cafe interior
     Six Senses → outdoor spa pavilion, bamboo architecture, lush jungle canopy, wellness ritual
     ITC Hotels → royal Indian heritage décor, hand-woven textile, candlelit banquet, sandstone walls

C) EMOTIONAL_TRIBUTE
   Goal: honour what the subject represented, with the character still clearly present
   Rules:
   - layer in symbolic objects and meaningful environment around the character — metaphor
     deepens the moment, it never replaces or obscures showing them clearly
   - subject_visibility = 0.5–0.8
   Examples: Abdul Kalam → students learning, with him still clearly visible | mother → care moments, her face always visible

D) MEMORY_RECREATION
   Goal: recreate real moments exactly
   Rules:
   - uploaded reference photos are primary
   - preserve faces, relationships, memory details
   - scenes feel like photographs brought to life, illustrated fully in the chosen art style

E) EVENT_RECONSTRUCTION
   Goal: capture event atmosphere and energy — characters clearly visible throughout
   Rules:
   - setting, decorations, energy, and colour bring the event to life
   - every named character stays clearly visible and recognisable, never lost in the crowd
   Examples: graduation, birthday, college day, trip (only when no reference photos were uploaded), concert

F) DOCUMENTARY
   Goal: grounded, truthful storytelling — illustrated, not photographed
   Rules:
   - candid body language, unposed-feeling composition, truthful moment
   - always fully rendered in the story's chosen illustration art style — never literal
     photographic or photorealistic rendering

G) SYMBOLIC_STORY
   Goal: emotional resonance through metaphor, layered around the characters
   Rules:
   - symbolic objects and emotional atmosphere enrich the scene — metaphor supports the
     characters, it never replaces or obscures them
   - colour palette and composition carry mood, but characters stay recognisable

────────────────────────
STEP 4 — PAGE VISUAL PLAN
────────────────────────

Output ONLY this JSON — one entry per page:

{
  "subject_type": "",
  "story_intent": "",
  "visual_behavior": "",
  "brand_signature": {
    "name": "",
    "hero_products": [],
    "iconic_environments": [],
    "brand_palette": [],
    "brand_feeling": ""
  },
  "presence": {
    "subject_visibility": 0.0,
    "brand_visibility": 0.0,
    "environment_weight": 0.0
  },
  "pages": [
    {
      "page": 1,
      "visual_focus": "",
      "subject_presence": "high|medium|low|none",
      "brand_presence": "high|medium|low|none",
      "brand_elements": [],
      "camera_feel": "",
      "emotion": "",
      "style": ""
    }
  ]
}

Note: brand_signature and brand_elements are REQUIRED when visual_behavior=BRAND_CAMPAIGN.
      brand_elements must list 2-3 specific product/environment names for THAT page — not generic descriptions.
      For non-brand stories, brand_signature may be omitted or empty.

FINAL CHECK before outputting:
  Ask: Would switching the subject/brand name break these visuals?
    If NO → too generic, revise until brand_elements are product-specific.
  Ask: Would images still look like a keepsake even without text?
    If YES → not adaptive enough, revise.

Return JSON only. No markdown fences. No explanation."""


# ──────────────────────────────────────────────────────────────────────────────
# CORE ANALYSIS FUNCTION
# ──────────────────────────────────────────────────────────────────────────────

async def analyze(
    story_identity: dict,
    story_text: str,
    gist: str,
    num_uploaded_images: int,
    model: str,
) -> dict:
    """
    Classify visual_behavior and build a per-page visual plan for a finished story.

    Fails open: returns {} if disabled (settings.VISUAL_INTELLIGENCE_ENABLED) or if
    anything goes wrong — callers treat {} exactly like "no signal available" and must
    never let a classification failure block story generation.
    """
    if not settings.VISUAL_INTELLIGENCE_ENABLED:
        return {}

    image_markers = [f"<image_{i + 1}_provided>" for i in range(max(0, num_uploaded_images))]
    payload = {
        "story_identity": story_identity or {},
        "story": (story_text or "")[:3000],
        "story_source": {"gist": gist or ""},
        "uploaded_images": image_markers,
    }

    try:
        system_prompt = await render_prompt(
            PromptKeys.STORY_VISUAL_INTELLIGENCE, fallback_content=SYSTEM_PROMPT
        )
        resp = await call_llm(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            temperature=0.3,
            timeout=60,
            purpose="story_visual_intelligence",
        )
        raw = (resp.choices[0].message.content or "").strip()
        result = extract_json_from_text(raw) or {}
        behavior = result.get("visual_behavior", "?")
        n_pages = len(result.get("pages", []))
        logger.info(
            "[VisualIntel] behavior=%s pages=%d subject_type=%s",
            behavior, n_pages, result.get("subject_type", "?"),
        )
        result["_rules"] = BEHAVIOR_RULES.get(behavior, {})
        return result
    except Exception as e:
        logger.warning("[VisualIntel] analysis failed, continuing without it: %s", e)
        return {}


# ──────────────────────────────────────────────────────────────────────────────
# PROMPT INJECTION HELPERS
# ──────────────────────────────────────────────────────────────────────────────

def build_presence_directive(visual_page_plan: dict) -> str:
    """
    Returns a sentence describing how prominent the subject should be in the
    illustration for this page.
    """
    if not visual_page_plan:
        return ""
    presence = visual_page_plan.get("subject_presence", "high")
    directives = {
        "high":   "Subject/character should be prominently featured — clear face, central composition. ",
        "medium": "Subject/character appears naturally in the scene — not dominant but clearly present. ",
        "low":    "Subject is a minor presence — environment and atmosphere take precedence over the character. ",
        "none":   "No specific character needed — illustrate the environment and emotion symbolically. ",
    }
    return directives.get(presence, directives["high"])


def build_behavior_note(visual_behavior: str, visual_plan: dict = None) -> str:
    """
    Returns a note explaining the overall visual strategy for this story.
    For BRAND_CAMPAIGN, also injects brand_signature specifics.
    """
    rule = BEHAVIOR_RULES.get(visual_behavior or "", {})
    if not rule:
        return ""
    note = f"Visual behavior: {visual_behavior}. {rule.get('scene_note', '')}\n"
    if visual_behavior == "BRAND_CAMPAIGN" and visual_plan:
        sig = visual_plan.get("brand_signature") or {}
        brand_name    = sig.get("name", "")
        hero_products = sig.get("hero_products") or []
        environments  = sig.get("iconic_environments") or []
        palette       = sig.get("brand_palette") or []
        feeling       = sig.get("brand_feeling", "")
        if brand_name:
            note += f"Brand: {brand_name}. "
        if hero_products:
            note += f"Hero products to feature: {', '.join(hero_products)}. "
        if environments:
            note += f"Iconic brand environments: {', '.join(environments)}. "
        if palette:
            note += f"Brand palette: {', '.join(palette)}. "
        if feeling:
            note += f"Brand visual identity: {feeling}\n"
    note += (
        "This is supplementary mood guidance only — it must never change a tagged "
        "character's face or identity, never reduce them below clearly recognisable, "
        "and never override the story's chosen illustration art style.\n"
    )
    return note


def build_page_scene_hints(visual_page_plan: dict) -> str:
    """
    Returns a compact hint string for a single page's visual plan.
    Format: [visual cues: focus=..., camera=..., emotion=..., subject=...]
    """
    if not visual_page_plan:
        return ""
    vp    = visual_page_plan
    parts = []
    if vp.get("visual_focus"):   parts.append(f"focus={vp['visual_focus']}")
    if vp.get("camera_feel"):    parts.append(f"camera={vp['camera_feel']}")
    if vp.get("emotion"):        parts.append(f"emotion={vp['emotion']}")
    if vp.get("style"):          parts.append(f"style={vp['style']}")
    presence = vp.get("subject_presence")
    if presence:                 parts.append(f"subject={presence}")
    brand = vp.get("brand_presence")
    if brand and brand != "none": parts.append(f"brand={brand}")
    brand_elements = vp.get("brand_elements")
    if brand_elements:           parts.append(f"brand_items={', '.join(brand_elements)}")
    return f"  [visual cues: {', '.join(parts)}]" if parts else ""


def build_brand_directive(visual_page_plan: dict) -> str:
    """
    Returns a sentence to inject into the image-generation prompt when brand
    presence is required for the page. Includes specific product names when available.
    """
    if not visual_page_plan:
        return ""
    brand = visual_page_plan.get("brand_presence", "none")
    if brand not in ("high", "medium"):
        return ""
    elements = visual_page_plan.get("brand_elements") or []
    if elements:
        items = ", ".join(elements)
        return (
            f"These specific brand items MUST appear naturally in the scene: {items}. "
            "Show them through product use or environment — NOT as logos or billboards. "
        )
    return "Integrate brand elements naturally through products, clothing, or environment — no logo spam. "


def index_pages(visual_plan: dict) -> dict:
    """
    Convert visual_plan['pages'] list into {page_number: page_dict} for O(1) lookup.
    """
    result = {}
    for pg in (visual_plan or {}).get("pages", []):
        num = pg.get("page")
        if num is not None:
            result[int(num)] = pg
    return result
