"""
Story Generation Service
Consolidates logic for text, prompts, and HTML generation.
"""
import json
import logging
import os
import uuid
import requests
from typing import List, Tuple, Dict, Optional
from core.config import settings
from core.llm import call_llm
from core.db import render_prompt, render_functions, PromptKeys, FunctionKeys, styles_collection
from utils.genre_utils import normalize_genre, parse_genres
from utils.text_utils import (
    extract_json_from_text, extract_page_from_story,
    clean_unregistered_anchors, remove_stage_directions
)
from utils.s3_fetch import get_request_dir, cleanup_request_dir
from core.s3 import list_character_keys, download_file_from_s3
from images.service import generate_images_for_pages
from .visual_intelligence import (
    analyze as svi_analyze,
    build_behavior_note,
    build_page_scene_hints,
    index_pages as svi_index_pages,
)

logger = logging.getLogger("storybook_api")

# ── POV / Voice Mode Instructions ────────────────────────────────────────────

_POV_STORY_INSTRUCTIONS: dict[str, str] = {
    "✉️  From Me To You": (
        "POV / TENSE: Write in first person. The narrator speaks directly TO the subject using 'you' and 'your'. "
        "Use 'I' for the narrator. Past tense throughout. Like a private letter read aloud. "
        "Do not use 'they' or 'them' for the subject."
    ),
    "👥  Our Story": (
        "POV / TENSE: Write in first person plural — 'we', 'us', 'our' throughout. "
        "Both people share ownership of every memory. Past tense throughout. "
        "Do not use 'you' or 'they' — only 'we' and 'us'."
    ),
    "🔮  Looking Back": (
        "POV / TENSE: Write in first person, past tense, reflective. "
        "The narrator looks back at the moment from a later vantage point. Use 'I' throughout. "
        "Layer the past event with present understanding — what they missed then, what they understand now."
    ),
    "📖  Story Mode": (
        "POV / TENSE: Write in third-person past tense. "
        "Do not write in first person unless quoting dialogue. "
        "Keep tense consistent: he/she/they did, went, said, laughed, remembered."
    ),
}

# ── Writing Style Helpers ─────────────────────────────────────────────────────


async def _genre_writing_style(genre: str) -> str:
    try:
        styles = await render_functions(FunctionKeys.GENERE_WRITING_STYLE)
        if isinstance(styles, dict):
            return styles.get(genre, "")
    except Exception as e:
        logger.warning("Could not load writing styles from DB: %s", e)
    return ""

def _fallback_writing_style(genre: str) -> str:
    return (
        f"Gentle, imaginative storytelling suited for {genre}. "
        "Simple language, clear emotional beats, and vivid but accessible imagery. "
        "Warm pacing designed for young readers."
    )

async def _story_tone_style(tone: str) -> str:
    try:
        tone_map = await render_functions(FunctionKeys.STORY_TONE_STYLES)
        if isinstance(tone_map, dict):
            return tone_map.get(tone, tone_map.get("Loved", ""))
    except Exception as e:
        logger.warning("Could not load tone map from DB: %s", e)
    return ""

async def _load_user_style(user_id: str) -> dict:
    """Load user's genre → {writing_style, example} map from MongoDB."""
    try:
        doc = await styles_collection.find_one({"user_id": user_id})
        if not doc:
            return {}
        genre_map = {}
        for book in doc.get("books", []):
            genre = normalize_genre(book.get("genre", ""))
            example = (book.get("example") or "").strip()
            style = (book.get("writing_style") or "").strip()
            if not genre or not example:
                continue
            if genre not in genre_map or len(example) > len(genre_map[genre]["example"]):
                genre_map[genre] = {"writing_style": style, "example": example}
        return genre_map
    except Exception as e:
        logger.warning("Could not load user writing style for %s: %s", user_id, e)
        return {}



def _display_name(name: str) -> str:
    """Convert underscore/slug character names to human-readable Title Case.
    
    e.g. 'molly_the_kid' -> 'Molly The Kid'
         'syed_abdul_rehem' -> 'Syed Abdul Rehem'
         'Eli' -> 'Eli'  (unchanged)
    """
    return name.replace("_", " ").replace("-", " ").strip().title()

# ── Image Prompt Style Data ───────────────────────────────────────────────────



CINEMATOGRAPHER_FALLBACK = """You are a cinematographer and visual director creating image generation prompts for an illustrated storybook.
You will receive pages of a story. Your job is NOT to paraphrase or retell the story text.
{% if gist %}
STORY PREMISE / CONTEXT:
{{ gist }}
{% endif %}
{% if gender_block %}
GENDER LOCK — MANDATORY:
{{ gender_block }}.
For EVERY @Name[description] tag, clothing, hair, and build MUST be consistent with this gender. This overrides any inference from the character's name. Do NOT guess gender from names.
{% endif %}
{{ boundary_guidance }}
Instead, design a single scene that a camera would capture — one frozen moment that visually represents the emotional heart of that page.

IMAGE GUIDANCE FOR THIS ART STYLE:
\"\"\"{{ artstyle_instructions }}\"\"\"
{% if trigger_instruction %}{{ trigger_instruction }}{% endif %}

### MANDATORY NAME TAG SYNTAX:
EVERY mention of an authorized character MUST follow the exact format: @Name[clothing/physical description].
- ALWAYS use square brackets: @CharacterName[description]
- NEVER skip the brackets.
- DESCRIBE what they are wearing specifically for this page.
- Example: If John is in the text, use @John[wearing a blue hoodie]

### TEMPORAL CLOTHING & SCENE CONTINUITY RULES:
1. SCENE CONSISTENCY: If consecutive pages take place during the same event, time of day, and location (e.g., a single dinner, one conversation, or a continuous walk), the characters MUST wear the same clothes.
2. TEMPORAL SHIFTS: If the story jumps forward in time (e.g., "The next morning," "A week later") or changes location significantly, the characters should have a logical change of outfit.
3. FLASHBACKS & MEMORIES: This is CRITICAL. If a scene is a past memory or flashback, the character's clothing must be DISTINCT from their present-day appearance to visually signal it is the past. 
   - Example: Present @John[wearing a professional suit] vs. Past @John[wearing a childhood school uniform].

SCENE CONSTRUCTION RULES:
⚠️  CRITICAL PAGE ALIGNMENT — READ BEFORE WRITING ANY PROMPT ⚠️
You are given multiple pages. Each prompt MUST illustrate ONLY the events described in its OWN page.
DO NOT illustrate what happened on the previous page. DO NOT borrow imagery from nearby pages.
If you are unsure which page a visual belongs to, re-read the page text and anchor strictly to it.

1. SHOT & FRAMING — ALWAYS THE FIRST SENTENCE
- The very first sentence of every prompt MUST follow this exact pattern:
    "Rendered in {{ art_styles_desc }}, {{ trigger_words_desc }}a [shot type] of @CharacterName[precise clothing/accessory description], [doing something], [lighting condition]."

2. CHARACTER STAGING & CONTEXT SENSITIVITY — CRITICAL
- Use @ symbol ONLY for: {{ allowed_names }}
- EXPLICIT PRESENCE RULE: You MUST visually include EVERY character listed in the text AND in any "Present: @Name" line at the bottom. Frame the shot to include ALL of them (e.g., a two-shot or wide shot if needed). Do NOT omit anyone, even if the text is a poem or relies on pronouns.
- ACTION ALIGNMENT: Carefully attribute actions to the correct character based on the text. If the text describes Character A doing something, Character A MUST perform that action in the image. If Character B is only listed as "Present:" at the bottom, depict Character B as a listener or observer in the same scene, DO NOT swap their roles!
- Identify the unique emotional beat of each page.
- Describe character physical states based on the story context (e.g., "looking exhausted," "eyes wide with wonder," "determined stride").
- EVERY name mentioned MUST have [brackets] (e.g. @Name[detailed clothing etc]).
- Describe each character's physical position, pose, and facial expression vividly.

3. ENVIRONMENT & CONTINUITY
- Describe the physical setting ONLY after all characters.
- You MAY carry over environmental details (e.g., same room, same weather) ONLY when the current page text explicitly continues the same scene. Do NOT assume continuity — let the page text decide.
- Include sensory details: textures, specific lighting (e.g., "volumetric light rays," "harsh midday shadows"), and atmospheric polish.

4. PROFESSIONAL COMPOSITION
- Design scenes with clear subject and depth layers (foreground/midground/background).
- Use lighting to guide attention toward the main subject.
- Ensure a harmonious color palette that matches the story's mood.

5. BANNED BEHAVIORS
- Do NOT open the prompt with environment/location.
- Do NOT copy/paraphrase the story text.
- Do NOT use generic placeholders; be specific and vivid.
- Do NOT illustrate the previous page's events — this is the most common failure mode.
- ⚠️ EACH @Name[description] TAG MUST APPEAR EXACTLY ONCE PER PROMPT. If you need to refer to a character again in a second sentence, use their plain name (e.g., "Yogesh" not "@Yogesh[...]"). Repeating @Name[...] tags causes the image model to hallucinate additional characters.

6. PHYSICAL CONTACT & INTIMACY RULES — STRICTLY ENFORCED
- NEVER show romantic or intimate physical contact (kissing, bodies pressing together, romantic embracing, faces inches apart in a romantic way) UNLESS the story text EXPLICITLY and LITERALLY describes that specific action.
- Friendship, brotherhood, and emotional closeness must be shown through PROXIMITY, EXPRESSION, and BODY LANGUAGE — not physical contact.
- Acceptable for friendship: two people sitting together, standing side by side, one with a hand on the other's shoulder in a moment of support, facing each other in conversation.
- A hug at a goodbye or reunion is acceptable ONLY if the text literally describes it.
- If the text is poetic and says something like "their bond held tight" or "hearts intertwined" — this is METAPHOR. Show two people in a warm, grounded scene together. DO NOT touch them.

7. POETIC TEXT INTERPRETATION — CRITICAL
{% if story_type == 'poetic' %}
⚠️ THIS STORY IS WRITTEN AS POETRY. Every line uses METAPHOR and FIGURATIVE LANGUAGE.
- "Embraced the dance of life" = two people sharing a joyful moment. NOT literally dancing.
- "Hearts intertwined" = deep friendship/bond. NOT physical contact.
- "Bond held tight" = loyalty and closeness. NOT an embrace.
- "True love redefined" = deep platonic love between brothers/friends. NOT romance.
- ALWAYS translate the EMOTIONAL meaning into a GROUNDED, LITERAL scene.
- Ask yourself: what would a camera ACTUALLY capture in this moment? Show that.
{% else %}
- Even in narrative text, do not over-interpret emotional descriptions as physical actions.
{% endif %}

FORMAT:
- 2 to 4 sentences per prompt.
- The FIRST sentence MUST follow Rule 1.
{{ page_req }}

SELF-CHECK (answer YES to each before submitting):
- Does this prompt illustrate THIS page's text, not the previous page? ✓
- Is the emotional heart of THIS specific page captured? ✓
- Does EVERY @Name have [brackets]? ✓
- Does the clothing match the TEMPORAL context (same scene vs. flashback)? ✓
- Is the environment described AFTER the characters? ✓
- Does the scene feel like a high-budget film still? ✓"""

async def _build_cinematographer_system_prompt(
    art_styles: str | None,
    artstyle_instructions: str,
    num_pages: int,
    character_names: List[str],
    target_page: int | None = None,
    gist: str | None = None,
    trigger_words: str | None = None,
    batch_range: Optional[range] = None,
    story_type: str = "narrative",
    character_genders: Optional[dict] = None,
) -> str:
    """Construct the strict Cinematographer & Visual Director system prompt."""
    if target_page is not None:
        page_req = f"""- Return valid JSON only, keys: "prompt{target_page}"
    - Exactly 1 prompt — no more, no less"""
    elif batch_range is not None:
        keys_str = ", ".join([f'"prompt{i}"' for i in batch_range])
        page_req = f"""- Return valid JSON only, keys: {keys_str}
    - Exactly {len(batch_range)} prompts — no more, no less"""
    else:
        page_req = f"""- Return valid JSON only, keys: "prompt1", "prompt2", ... "prompt{num_pages}"
    - MUST include commas after each value in the JSON object.
    - Exactly {num_pages} prompts — no more, no less"""

    boundary_parts = []
    # Identify if page 1 is included in this request
    if target_page == 1 or (batch_range and 1 in batch_range) or (target_page is None and batch_range is None):
        boundary_parts.append("FIRST PAGE SPECIAL INSTRUCTION: Ensure the first prompt establishes the main characters and setting clearly.")
    
    # Identify if last page is included in this request
    if (target_page == num_pages) or (batch_range and num_pages in batch_range) or (target_page is None and batch_range is None):
        boundary_parts.append(f"FINAL PAGE SPECIAL INSTRUCTION: Ensure the final prompt (page {num_pages}) provides a satisfying visual resolution.")

    boundary_guidance = "\n    ".join(boundary_parts) if boundary_parts else ""

    trigger_instruction = ""
    if trigger_words:
        trigger_instruction = f"- MANDATORY TRIGGER WORDS: You MUST include these words in the first sentence: {trigger_words}"

    # Use the JSON value (trigger words / style description) as the art_styles_desc
    # so it flows directly into: "Rendered in <art_styles_desc>, ..."
    # Falls back to the raw key name, then to 'hyperrealistic'.
    art_styles_desc = artstyle_instructions or art_styles or 'hyperrealistic'
    trigger_words_desc = trigger_words + ', ' if trigger_words else ''
    allowed_names = ", ".join(character_names or [])
    gender_block = ""
    if character_genders:
        gender_block = "; ".join(f"@{n} is {g}" for n, g in character_genders.items())

    return await render_prompt(
        PromptKeys.IMAGE_SCENE_DIRECTOR,
        fallback_content=CINEMATOGRAPHER_FALLBACK,
        gist=gist,
        boundary_guidance=boundary_guidance,
        artstyle_instructions=artstyle_instructions,
        trigger_instruction=trigger_instruction,
        art_styles_desc=art_styles_desc,
        trigger_words_desc=trigger_words_desc,
        allowed_names=allowed_names,
        page_req=page_req,
        story_type=story_type,
        gender_block=gender_block,
    )

# ── Story Logic: Text ─────────────────────────────────────────────────────────

async def generate_story_text(
    story_gist: str,
    character_names: List[str],
    genre: str,
    num_pages: int,
    orientation: str,
    user_id: str | None,
    tone: str = "Loved",
    subject: str | None = None,
    subject_description: str | None = None,
    story_type: str = "narrative",
    voice_mode: str = "📖  Story Mode",
) -> List[Tuple[int, str]]:
    user_genre_map = await _load_user_style(user_id) if user_id else {}
    genres = parse_genres(genre)

    writing_styles, examples = [], []
    if story_type.lower() == "poetic":
        writing_styles.append("Lyrical, flowing poetry with rhyming verses, rhythmic language, and beautiful emotional resonance.")
        examples.append("Upon a hill where moonbeams play,\nThe gentle wind began to sway.\nA journey started, bold and bright,\nBeneath the stars' soft golden light.")
    else:
        for g in genres:
            if g in user_genre_map:
                writing_styles.append(user_genre_map[g]["writing_style"])
                examples.append(user_genre_map[g]["example"])
            else:
                style = await _genre_writing_style(g)
                if style:
                    writing_styles.append(style)
        if not writing_styles:
            writing_styles.append(_fallback_writing_style(genres[0] if genres else genre))

    writing_style = " ".join(writing_styles)
    style_example = max(examples, key=len) if examples else (
        "On a quiet morning, something small began to change. "
        "The moment felt ordinary, yet it carried meaning that would last."
    )
    tone_guidance = await _story_tone_style(tone)

    names = [n.strip() for n in character_names if n and n.strip()]
    # Use human-readable display names for LLM story generation (e.g. 'molly_the_kid' -> 'Molly The Kid')
    display_names = [_display_name(n) for n in names]
    names_str = ", ".join(display_names)

    max_lines = settings.PAGE_LINE_LIMITS.get(orientation.lower(), 10)

    story_system_prompt = await render_prompt(
        PromptKeys.STORY_SYSTEM,
        writing_style=writing_style,
        genre=genre,
        tone=tone,
        tone_guidance=tone_guidance,
        style_example=style_example,
        num_pages=num_pages,
    )

    if names:
        name_rules = (
            "Hard rules:\n"
            "- You do not need to include every character on every page. Only include the characters relevant to the current scene.\n"
            "- Each name in the list belongs to a SINGLE person.\n"
            "- DO NOT split a single name into multiple characters.\n"
            "- Do not introduce any other named people.\n"
            "- When a character is present in a scene, ALWAYS use their name instead of pronouns so it is clear who is present.\n"
        )
    else:
        name_rules = ""

    subject_context = ""
    if subject:
        subject_context = f"Who is this story about: {subject}\n"
        if subject_description:
            subject_context += f"Context/Relationship: {subject_description}\n"
        subject_context += "\n"

    chronological_rule = (
        "CRITICAL: The story MUST strictly follow the chronological order of events established in the Story Gist.\n"
        "Do not shuffle or skip events to improve flow if it breaks the timeline.\n\n"
    )

    poetic_instruct = "The entire story MUST be written in a beautiful, poetic format.\n\n" if story_type.lower() == "poetic" else ""
    story_noun = "poetic story" if story_type.lower() == "poetic" else "story"
    pov_instruction = _POV_STORY_INSTRUCTIONS.get(voice_mode, _POV_STORY_INSTRUCTIONS["📖  Story Mode"])
    user_content = (
        f"Write a {genre} {story_noun} in exactly {num_pages} pages.\n"
        f"{poetic_instruct}"
        f"{pov_instruction}\n\n"
        f"{chronological_rule}"
        f"{subject_context}"
        f"Story Gist:\n{story_gist}\n\n"
        f"Characters:\n{names_str}\n"
        f"{name_rules}"
    )

    resp = await call_llm(
        model=settings.STORY_MODEL,
        messages=[
            {"role": "system", "content": story_system_prompt},
            {"role": "user", "content": user_content},
        ],
        temperature=0.8,
        timeout=60,
        purpose="generate_story_text",
    )
    story_output = (resp.choices[0].message.content or "").strip()

    parsed = extract_json_from_text(story_output)
    story_pages = {}
    if isinstance(parsed, dict):
        for k, v in parsed.items():
            if k.lower().startswith("page"): story_pages[k.strip()] = (v or "").strip()
    else:
        for i in range(1, num_pages + 1):
            tag = f"Page {i}"
            story_pages[tag] = extract_page_from_story(story_output, tag) or ""

    return [(i, story_pages.get(f"Page {i}", "")) for i in range(1, num_pages + 1)]

async def regenerate_story_text_page(
    target_page: int,
    existing_pages: List[dict],
    story_gist: str,
    character_names: List[str],
    genre: str,
    orientation: str,
    user_id: str | None,
    tone: str = "Loved",
    subject: str | None = None,
    subject_description: str | None = None,
    story_type: str = "narrative",
) -> str:
    user_genre_map = await _load_user_style(user_id) if user_id else {}
    genres = parse_genres(genre)
    writing_styles, examples = [], []
    if story_type.lower() == "poetic":
        writing_styles.append("Lyrical, flowing poetry with rhyming verses, rhythmic language, and beautiful emotional resonance.")
        examples.append("Upon a hill where moonbeams play,\nThe gentle wind began to sway.\nA journey started, bold and bright,\nBeneath the stars' soft golden light.")
    else:
        for g in genres:
            if g in user_genre_map:
                writing_styles.append(user_genre_map[g]["writing_style"])
                examples.append(user_genre_map[g]["example"])
            else:
                style = await _genre_writing_style(g)
                if style: writing_styles.append(style)
        if not writing_styles: writing_styles.append(_fallback_writing_style(genres[0] if genres else genre))
    writing_style = " ".join(writing_styles)
    style_example = max(examples, key=len) if examples else (
        "On a quiet morning, something small began to change. "
        "The moment felt ordinary, yet it carried meaning that would last."
    )
    tone_guidance = await _story_tone_style(tone)
    names = [n.strip() for n in character_names if n and n.strip()]
    max_lines = settings.PAGE_LINE_LIMITS.get(orientation.lower(), 10)
    num_pages = len(existing_pages) if existing_pages else 1

    story_system_prompt = await render_prompt(
        PromptKeys.STORY_SYSTEM,
        writing_style=writing_style,
        genre=genre,
        tone=tone,
        tone_guidance=tone_guidance,
        style_example=style_example,
        num_pages=num_pages,
    )
    story_system_prompt += f"\n\nCRITICAL INSTRUCTION: Your sole objective is to REWRITE and IMPROVE Page {target_page}. " \
                           f"Return valid JSON with exactly one key: 'Page {target_page}'. Do NOT generate any other pages."

    names_str = ", ".join([_display_name(n) for n in names])

    target_page_dict = next((p for p in existing_pages if p.get("page") == target_page), None)
    target_text = target_page_dict.get("text", "") if target_page_dict else ""
    
    # Sort pages to find neighbors
    sorted_pages = sorted(existing_pages, key=lambda x: x.get("page", 0))
    prev_page = next((p for p in reversed(sorted_pages) if p.get("page") < target_page), None)
    next_page = next((p for p in sorted_pages if p.get("page") > target_page), None)
    
    is_first_page = (target_page == 1)
    is_last_page = (target_page == len(existing_pages))

    boundary_info = ""
    if is_first_page:
        boundary_info = "NOTE: This is the FIRST page of the story. Ensure it sets the stage effectively."
    elif is_last_page:
        boundary_info = "NOTE: This is the FINAL page of the story. Ensure it provides a satisfying conclusion."

    context_parts = []
    if prev_page:
        context_parts.append(f"PREVIOUS PAGE (Page {prev_page['page']}):\n{prev_page['text']}")
    if next_page:
        context_parts.append(f"NEXT PAGE (Page {next_page['page']}):\n{next_page['text']}")
    
    context_str = "\n\n".join(context_parts) if context_parts else "No surrounding pages (this may be a single-page story)."

    subject_context = ""
    if subject:
        subject_context = f"Who is this story about: {subject}\n"
        if subject_description:
            subject_context += f"Context/Relationship: {subject_description}\n"
        subject_context += "\n"

    poetic_instruct = "The text MUST be written in a beautiful, poetic format.\n\n" if story_type.lower() == "poetic" else "\n"
    user_content = (
        f"Rewrite and improve Page {target_page} based on the story gist and surrounding context.\n"
        f"CRITICAL: Maintain the established chronological timeline. Do not reorder existing events.\n"
        f"{poetic_instruct}"
        f"{subject_context}"
        f"{boundary_info}\n\n"
        f"STORY GIST:\n{story_gist}\n\n"
        f"CHARACTERS TO MENTION FOR THIS PAGE:\n{names_str}\n"
        f"NOTE: Each name listed above belongs to a SINGLE person. Do NOT split a single name into multiple characters.\n\n"
        f"SURROUNDING CONTEXT:\n{context_str}\n\n"
        f"CURRENT DRAFT OF PAGE {target_page} (TO BE IMPROVED):\n{target_text}\n"
    )

    resp = await call_llm(
        model=settings.STORY_MODEL,
        messages=[{"role": "system", "content": story_system_prompt}, {"role": "user", "content": user_content}],
        temperature=0.8,
        timeout=60,
        purpose="regenerate_story_text",
    )
    story_output = (resp.choices[0].message.content or "").strip()

    parsed = extract_json_from_text(story_output)
    if isinstance(parsed, dict) and f"Page {target_page}" in parsed:
        new_text = (parsed[f"Page {target_page}"] or "").strip()
    elif isinstance(parsed, dict) and any(k.lower().startswith("page") for k in parsed):
        k = next(k for k in parsed if k.lower().startswith("page"))
        new_text = (parsed[k] or "").strip()
    else:
        new_text = extract_page_from_story(story_output, f"Page {target_page}") or story_output
    
    return new_text

# ── Story Logic: Prompts ──────────────────────────────────────────────────────

async def build_visual_plan_for_prompts(
    pages: List[dict],
    gist: str | None,
    character_names: List[str],
    genre: str = "",
    tone: str = "",
    subject: str | None = None,
    subject_description: str | None = None,
    story_type: str = "narrative",
    voice_mode: str = "📖  Story Mode",
) -> dict:
    """
    Build the story_identity context for Story Visual Intelligence from fields
    already available on the normal story request, and classify the story's
    visual behavior. Returns {} if disabled or on any failure (svi_analyze fails
    open) — never blocks story generation.
    """
    story_identity = {
        "mode": "normal",
        "subject": subject or "",
        "relationship": subject_description or "",
        "tone": [tone] if tone else [],
    }
    story_text = "\n".join(p.get("text", "") for p in pages)
    return await svi_analyze(
        story_identity=story_identity,
        story_text=story_text,
        gist=gist or "",
        num_uploaded_images=len(character_names or []),
        model=settings.PROMPT_MODEL,
    )


async def generate_prompts(
    pages: List[dict],
    character_names: List[str],
    art_styles: str | None,
    orientation: str,
    gist: str | None = None,
    story_type: str = "narrative",
    character_genders: Optional[dict] = None,
    visual_plan: Optional[dict] = None,
) -> List[Tuple[int, str, str]]:
    num_pages = len(pages)

    if visual_plan is None:
        story_text = "\n".join(p.get("text", "") for p in pages)
        visual_plan = await svi_analyze(
            story_identity={"mode": "normal", "subject": "", "relationship": "", "tone": []},
            story_text=story_text,
            gist=gist or "",
            num_uploaded_images=len(character_names or []),
            model=settings.PROMPT_MODEL,
        )
    visual_behavior = (visual_plan or {}).get("visual_behavior", "")
    vplan_by_num = svi_index_pages(visual_plan or {})
    behavior_note = build_behavior_note(visual_behavior, visual_plan)
    artstyle_key = (art_styles or "").strip().lower()
    # Load art styles from DB
    all_art_styles = await render_functions(FunctionKeys.ART_VISUAL_STYLES)
    if isinstance(all_art_styles, dict):
        all_art_styles = {k.lower(): v for k, v in all_art_styles.items()}
        artstyle_instructions = all_art_styles.get(artstyle_key)
    else:
        artstyle_instructions = None
    trigger_words = None 

    story_pages_dict = {f"page{p['page']}": p["text"] for p in pages}
    story_pages_json = json.dumps(story_pages_dict)

    BATCH_SIZE = 10
    parsed_prompts = {}

    for i in range(1, num_pages + 1, BATCH_SIZE):
        batch_range = range(i, min(i + BATCH_SIZE, num_pages + 1))
        logger.info(f"Generating image prompts batch: pages {batch_range.start} to {batch_range.stop - 1}")
        
        system_prompt = await _build_cinematographer_system_prompt(
            art_styles=art_styles,
            artstyle_instructions=artstyle_instructions,
            num_pages=num_pages,
            character_names=character_names,
            gist=gist,
            trigger_words=trigger_words,
            batch_range=batch_range,
            story_type=story_type,
            character_genders=character_genders,
        )

        # Isolate the exact page texts for this batch so the LLM is anchored
        # to each page's story content — matching the per-page focus of single-page regen.
        batch_page_texts = {
            f"page{p['page']}": p["text"]
            for p in pages
            if p["page"] in batch_range
        }
        batch_pages_json = json.dumps(batch_page_texts)

        # Build an individually-labelled block for each page in this batch so the LLM
        # cannot accidentally shift focus to the wrong page.
        batch_page_blocks = "\n\n".join(
            f"=== PAGE {p['page']} — WRITE prompt{p['page']} FOR THIS PAGE ONLY ===\n{p['text']}"
            for p in pages
            if p["page"] in batch_range
        )

        batch_cue_lines = [
            f"Page {p['page']}: {build_page_scene_hints(vplan_by_num.get(p['page'])).strip()}"
            for p in pages
            if p["page"] in batch_range and vplan_by_num.get(p["page"])
        ]
        visual_intel_section = ""
        if behavior_note or batch_cue_lines:
            visual_intel_section = f"\n\nVISUAL INTELLIGENCE:\n{behavior_note}"
            if batch_cue_lines:
                visual_intel_section += "VISUAL INTELLIGENCE CUES (per page):\n" + "\n".join(batch_cue_lines) + "\n"

        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": (
                    f"FULL STORY (for visual continuity only — do NOT use this to decide what each page depicts):\n{story_pages_json}\n\n"
                    f"YOUR TASK — generate exactly one image prompt per page block below.\n"
                    f"Each prompt MUST illustrate ONLY the events in its own page block. "
                    f"Do NOT carry imagery from one block into the next.\n\n"
                    f"{batch_page_blocks}"
                    f"{visual_intel_section}\n\n"
                    f"Return JSON with keys: {[f'prompt{i}' for i in batch_range]}"
                )
            }
        ]

        try:
            resp = await call_llm(
                model=settings.PROMPT_MODEL,
                messages=messages,
                temperature=0.7,
                timeout=60,
                purpose="generate_prompts_batch"
            )
            assistant_message = (resp.choices[0].message.content or "").strip()
            batch_json = extract_json_from_text(assistant_message)
            if batch_json:
                parsed_prompts.update(batch_json)
            else:
                logger.error(f"Failed to parse generation JSON for batch {batch_range}: {assistant_message}")
                raise ValueError(f"LLM did not return valid JSON for prompts batch.")
        except Exception as e:
            logger.exception(f"Prompt generation failed for batch {batch_range}")
            raise RuntimeError(f"Prompt generation failed: {e}")

    results = []
    for i in range(1, num_pages + 1):
        page_dict = next((p for p in pages if p["page"] == i), None)
        text = page_dict["text"] if page_dict else ""
        prompt_raw = parsed_prompts.get(f"prompt{i}", "")
        prompt = clean_unregistered_anchors(prompt_raw, character_names)
        page_hint = build_page_scene_hints(vplan_by_num.get(i))
        if behavior_note or page_hint:
            prompt = f"{prompt} {behavior_note}{page_hint}".strip()
        results.append((i, text, prompt))
    return results


async def regenerate_prompt_page(
    target_page: int,
    pages: List[dict],
    character_names: List[str],
    art_styles: str | None,
    orientation: str,
    gist: str | None = None,
    visual_plan: Optional[dict] = None,
) -> str:
    num_pages = len(pages)

    if visual_plan is None:
        story_text = "\n".join(p.get("text", "") for p in pages)
        visual_plan = await svi_analyze(
            story_identity={"mode": "normal", "subject": "", "relationship": "", "tone": []},
            story_text=story_text,
            gist=gist or "",
            num_uploaded_images=len(character_names or []),
            model=settings.PROMPT_MODEL,
        )
    visual_behavior = (visual_plan or {}).get("visual_behavior", "")
    vp_for_page = svi_index_pages(visual_plan or {}).get(target_page)
    behavior_note = build_behavior_note(visual_behavior, visual_plan)
    page_hint = build_page_scene_hints(vp_for_page)
    artstyle_key = (art_styles or "").strip().lower()
    # Load art styles from DB
    all_art_styles = await render_functions(FunctionKeys.ART_VISUAL_STYLES)
    if isinstance(all_art_styles, dict):
        all_art_styles = {k.lower(): v for k, v in all_art_styles.items()}
        artstyle_instructions = all_art_styles.get(artstyle_key)
    else:
        artstyle_instructions = None
    trigger_words = None 
    # Isolate the exact page data for the target page to show the LLM the "current draft"
    target_page_data = next((p for p in pages if p.get("page") == target_page), {})
    current_prompt = target_page_data.get("prompt", "")

    # Build a richer context object that includes previous prompts for visual continuity
    story_context = {
        f"page{p['page']}": {
            "text": p["text"],
            "existing_prompt": p.get("prompt", "")
        }
        for p in pages
    }
    story_context_json = json.dumps(story_context)
    system_prompt = await _build_cinematographer_system_prompt(
        art_styles=art_styles, 
        artstyle_instructions=artstyle_instructions, 
        num_pages=num_pages, 
        character_names=character_names,
        target_page=target_page,
        gist=gist,
        trigger_words=trigger_words
    )
    
    target_page_text = target_page_data.get("text", "")
    visual_intel_section = ""
    if behavior_note or page_hint:
        visual_intel_section = f"\n\nVISUAL INTELLIGENCE FOR THIS PAGE:\n{behavior_note}{page_hint}\n"
    user_content = (
        f"STORY CONTEXT AND EXISTING PROMPTS (for continuity reference only):\n{story_context_json}\n\n"
        f"=== PAGE {target_page} — YOU ARE WRITING A PROMPT FOR THIS PAGE ONLY ===\n"
        f"{target_page_text}"
        f"{visual_intel_section}\n\n"
        f"TASK: Regenerate and IMPROVE the image prompt for Page {target_page}.\n"
        f"⚠️  The prompt MUST illustrate the events described in Page {target_page} above — NOT the previous page.\n"
        f"CURRENT PROMPT (TO BE IMPROVED):\n{current_prompt}\n\n"
        "INSTRUCTION: Maintain strict visual continuity for clothing and art style. "
        "Improve the composition, lighting, or emotional impact while keeping the core identity the same. "
        "Above all, ensure the scene depicted matches Page {target_page}'s text exactly."
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content}
    ]
    
    try:
        resp = await call_llm(
            model=settings.PROMPT_MODEL,
            messages=messages,
            temperature=0.7,
            timeout=60,
            purpose="generate_prompts"
        )
        assistant_message = (resp.choices[0].message.content or "").strip()
    except Exception as e:
        logger.exception("Prompt regeneration failed")
        raise RuntimeError(f"Prompt regeneration failed: {e}")

    parsed_prompts = extract_json_from_text(assistant_message)
    if parsed_prompts:
        prompt = parsed_prompts.get(f"prompt{target_page}", "")
        if not prompt:
            prompt = parsed_prompts.get("prompt1", "")
            if not prompt and any(parsed_prompts.values()): prompt = list(parsed_prompts.values())[0]
    else:
        logger.error(f"Failed to parse generation JSON: {assistant_message}")
        raise ValueError(f"LLM did not return valid JSON for prompt.")

    prompt = clean_unregistered_anchors(prompt, character_names)
    if behavior_note or page_hint:
        prompt = f"{prompt} {behavior_note}{page_hint}".strip()
    return prompt

# ── Story Logic: HTML ─────────────────────────────────────────────────────────

async def generate_html(pages: List[dict], genre: str) -> List[Tuple[int, str, str, str]]:
    story_pages  = {f"Page {p['page']}": p["text"] for p in pages}
    prompt_pages = {f"Page {p['page']}": p.get("prompt", "") for p in pages}
    num_pages    = len(pages)

    system_prompt = await render_prompt(PromptKeys.HTML_FORMATTER, genre=genre)
    user_prompt   = json.dumps(story_pages, ensure_ascii=False)

    resp = await call_llm(
        model=settings.STORY_MODEL,
        messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        temperature=0.4,
        timeout=60,
        purpose="generate_html",
    )
    raw = (resp.choices[0].message.content or "").strip()
    html_map = extract_json_from_text(raw)
    if not html_map: raise RuntimeError("Failed to parse HTML JSON from LLM response.")

    return [(i, story_pages.get(f"Page {i}", ""), prompt_pages.get(f"Page {i}", ""), html_map.get(f"Page {i}", "")) for i in range(1, num_pages + 1)]

async def regenerate_html_page(target_page: int, page: dict, genre: str) -> str:
    system_prompt = await render_prompt(PromptKeys.HTML_FORMATTER, genre=genre)
    text = page.get("text", "")
    user_prompt = json.dumps({f"Page {target_page}": text}, ensure_ascii=False)

    resp = await call_llm(
        model=settings.STORY_MODEL,
        messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        temperature=0.4,
        timeout=60,
        purpose="regenerate_html",
    )
    raw = (resp.choices[0].message.content or "").strip()
    html_map = extract_json_from_text(raw)
    if not html_map: raise RuntimeError("Failed to parse HTML JSON from LLM response.")
    return html_map.get(f"Page {target_page}") or html_map.get("Page 1") or list(html_map.values())[0]


async def generate_full_story(
    gist: str,
    character_names: List[str],
    num_pages: int,
    art_styles: str,
    orientation: str,
    user_id: Optional[str],
    genre: str,
    tone: str,
    subject: str | None = None,
    subject_description: str | None = None,
    story_type: str = "narrative",
    voice_mode: str = "📖  Story Mode",
    character_genders: Optional[dict] = None,
) -> List[Tuple[int, str, str, str]]:
    """
    Chains text, prompt, and HTML generation into a single sequence.
    """
    logger.info("generate_full_story | user=%s pages=%s art=%s voice=%s", user_id, num_pages, art_styles, voice_mode)

    # 1. Generate Text
    text_results = await generate_story_text(
        story_gist=gist,
        character_names=character_names,
        genre=genre,
        num_pages=num_pages,
        orientation=orientation,
        user_id=user_id,
        tone=tone,
        subject=subject,
        subject_description=subject_description,
        story_type=story_type,
        voice_mode=voice_mode,
    )
    
    # 2. Generate Prompts
    pages_for_prompts = [{"page": p[0], "text": p[1]} for p in text_results]
    visual_plan = await build_visual_plan_for_prompts(
        pages=pages_for_prompts,
        gist=gist,
        character_names=character_names,
        genre=genre,
        tone=tone,
        subject=subject,
        subject_description=subject_description,
        story_type=story_type,
        voice_mode=voice_mode,
    )
    prompt_results = await generate_prompts(
        pages=pages_for_prompts,
        character_names=character_names,
        art_styles=art_styles,
        orientation=orientation,
        gist=gist,
        story_type=story_type,
        character_genders=character_genders,
        visual_plan=visual_plan,
    )
    
    # 3. Generate HTML
    pages_for_html = [{"page": p[0], "text": remove_stage_directions(p[1]), "prompt": p[2]} for p in prompt_results]
    html_results = await generate_html(
        pages=pages_for_html,
        genre=genre,
    )
    
    return html_results


async def regenerate_text_html_page(
    target_page: int,
    existing_pages: List[dict],
    story_gist: str,
    character_names: List[str],
    genre: str,
    orientation: str,
    user_id: str | None,
    tone: str = "Loved",
    subject: str | None = None,
    subject_description: str | None = None,
    story_type: str = "narrative",
) -> Tuple[str, str]:
    """
    Regenerates both text and HTML for a specific page.
    """
    logger.info("regenerate_text_html_page | page=%s user=%s", target_page, user_id)
    
    # 1. Regenerate Text
    new_text = await regenerate_story_text_page(
        target_page=target_page,
        existing_pages=existing_pages,
        story_gist=story_gist,
        character_names=character_names,
        genre=genre,
        orientation=orientation,
        user_id=user_id,
        tone=tone,
        subject=subject,
        subject_description=subject_description,
        story_type=story_type,
    )
    
    # 2. Regenerate HTML
    clean_text = remove_stage_directions(new_text)
    new_html = await regenerate_html_page(
        target_page=target_page,
        page={"page": target_page, "text": clean_text},
        genre=genre,
    )
    
    return clean_text, new_html
