"""
story.py — Story page text generation.
Ports generate_story_pages() (GPT-4o-mini) and
generate_bedtime_story_pages() (Gemini 3.5 Flash multimodal) from bedtime-story.py.
"""

from __future__ import annotations
import io
import re
import json
import base64

import httpx
from PIL import Image

from story_mode.config import (
    AUDIENCE_PRESETS, AUDIENCE_CHOICES,
    VOICE_MODE_DEFAULT,
    settings,
)
from story_mode.utils import _extract_json_array  # shared robust JSON parser
from story_mode.exceptions import SafetyViolationError


STORY_BRACKETED_CHAR_PATTERN = re.compile(r"@([A-Za-z][A-Za-z0-9 _-]*?)\[([^\]]*)\]")
STORY_BARE_CHAR_PATTERN = re.compile(r"@([A-Za-z][A-Za-z0-9_-]*)")
STORY_UNTAGGED_HUMAN_NOUN_PATTERN = re.compile(
    r"\b(?:(?:small|tiny|distant|far|blurred|faded|translucent|shadowy|silhouetted|"
    r"background|memory|memory-like|reflected|partial|unnamed|extra|random)\s+){0,5}"
    r"(?:girl|girls|boy|boys|woman|women|man|men|person|people|child|children|"
    r"family|families|couple|couples|bystander|bystanders|stranger|strangers|"
    r"passerby|passersby|crowd|crowds|silhouette|silhouettes|figure|figures)\b(?!['’]s)",
    re.IGNORECASE,
)


def _story_norm_name(name: str) -> str:
    return " ".join((name or "").strip().lower().split())


def _story_tag_details(name: str, char_anchors: dict[str, str] | None = None) -> str:
    anchor = (char_anchors or {}).get(name, "").strip()
    if not anchor:
        anchor = (
            "same exact person from the uploaded reference portrait, clear readable face, "
            "foreground or midground"
        )
    return re.sub(r"\s+", " ", anchor.replace("[", "(").replace("]", ")")).strip()


def _story_tag(name: str, char_anchors: dict[str, str] | None = None) -> str:
    return f"@{name}[{_story_tag_details(name, char_anchors)}]"


def _story_prompt_tagged_names(prompt: str, allowed_names: list[str]) -> list[str]:
    by_norm = {_story_norm_name(name): name for name in allowed_names}
    seen: set[str] = set()
    names: list[str] = []

    def push(raw_name: str) -> None:
        canonical = by_norm.get(_story_norm_name(raw_name))
        if canonical and canonical not in seen:
            seen.add(canonical)
            names.append(canonical)

    for match in STORY_BRACKETED_CHAR_PATTERN.finditer(prompt or ""):
        push(match.group(1))
    for match in STORY_BARE_CHAR_PATTERN.finditer(prompt or ""):
        push(match.group(1))
    return names


def _story_canonical_cast_names(raw_cast: object, allowed_names: list[str]) -> list[str]:
    by_norm = {_story_norm_name(name): name for name in allowed_names}
    by_first: dict[str, list[str]] = {}
    for name in allowed_names:
        norm = _story_norm_name(name)
        if norm:
            by_first.setdefault(norm.split()[0], []).append(name)

    if isinstance(raw_cast, str):
        candidates = re.split(r"\s*(?:,|/|\||&|\+|\band\b)\s*", raw_cast)
    elif isinstance(raw_cast, list):
        candidates = [str(item) for item in raw_cast]
    else:
        candidates = []

    resolved: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        norm = _story_norm_name(candidate)
        if not norm:
            continue
        canonical = by_norm.get(norm)
        if not canonical:
            first_matches = by_first.get(norm.split()[0], [])
            if len(first_matches) == 1:
                canonical = first_matches[0]
        if canonical and canonical not in seen:
            seen.add(canonical)
            resolved.append(canonical)
    return resolved


def _story_prompt_plain_names(prompt: str, allowed_names: list[str]) -> list[str]:
    prompt = prompt or ""
    seen: set[str] = set()
    names: list[str] = []
    for name in allowed_names:
        norm = _story_norm_name(name)
        first = norm.split()[0] if norm else ""
        full_pat = rf"\b{re.escape(name)}\b"
        first_pat = rf"\b{re.escape(first)}\b" if first else ""
        if re.search(full_pat, prompt, re.IGNORECASE) or (
            first_pat and re.search(first_pat, prompt, re.IGNORECASE)
        ):
            if name not in seen:
                seen.add(name)
                names.append(name)
    return names


def _normalize_quick_page_casts(pages: list[dict], characters: list[dict]) -> list[dict]:
    allowed_names = [
        (c.get("name") or "").strip()
        for c in characters
        if (c.get("name") or "").strip()
    ]
    if not allowed_names:
        return pages

    for page in pages:
        cast = _story_canonical_cast_names(page.get("featured_characters"), allowed_names)
        if not cast:
            cast = _story_prompt_tagged_names(str(page.get("image_prompt", "")), allowed_names)
        if not cast:
            cast = _story_prompt_plain_names(str(page.get("image_prompt", "")), allowed_names)
        if not cast and len(allowed_names) == 1:
            cast = [allowed_names[0]]
        page["featured_characters"] = cast
    return pages


def _story_environment_hint(prompt: str) -> str:
    hint = STORY_BRACKETED_CHAR_PATTERN.sub("", prompt or "")
    hint = STORY_BARE_CHAR_PATTERN.sub("", hint)
    hint = STORY_UNTAGGED_HUMAN_NOUN_PATTERN.sub("scenery", hint)
    hint = re.sub(r"\s+", " ", hint).strip(" ,.;:-")
    return hint[:320]


def _rewrite_page_visual_cast(
    page: dict,
    cast_names: list[str],
    char_anchors: dict[str, str] | None = None,
) -> None:
    tags = [_story_tag(name, char_anchors) for name in cast_names]
    count = len(cast_names)
    if count == 1:
        cast_text = f"a clear medium shot of {tags[0]} alone"
    elif count == 2:
        cast_text = f"a clear medium two-shot of {tags[0]} and {tags[1]} together"
    else:
        cast_text = f"a clear medium group shot of {', '.join(tags[:-1])}, and {tags[-1]} together"

    environment = _story_environment_hint(str(page.get("image_prompt", "")))
    page["featured_characters"] = list(cast_names)
    environment_text = f" Scene setting details: {environment}." if environment else ""
    page["image_prompt"] = (
        f"{cast_text}. Every listed character is foreground or midground with a readable face, "
        "copied from their own uploaded reference portrait. "
        "No one is tiny, distant, faded, silhouetted, reflected, background, or memory-like. "
        "Background contains scenery and objects only, with no extra human-like shapes."
        f"{environment_text}"
    )


def _enforce_quick_character_coverage(
    pages: list[dict],
    characters: list[dict],
    char_anchors: dict[str, str] | None = None,
) -> list[dict]:
    """
    Repair LLM page plans that under-use one uploaded character.

    The LLM sometimes obeys no-extras rules by collapsing a 3-character story
    into two characters. Quick Mode must never drop an uploaded character.
    """
    pages = _normalize_quick_page_casts(pages, characters)
    if len(characters) < 3 or not pages:
        return pages

    names = [(c.get("name") or "").strip() for c in characters if (c.get("name") or "").strip()]
    if len(names) < 3:
        return pages

    required_casts = [
        [names[0], names[1]],
        [names[0], names[2]],
        [names[1], names[2]],
        names[:3],
    ]
    target_indexes = [
        max(0, min(len(pages) - 1, round((len(pages) - 1) * ratio)))
        for ratio in (0.18, 0.42, 0.66, 0.92)
    ]

    used_indexes: set[int] = set()
    repaired: list[tuple[int, list[str]]] = []
    for cast, preferred_idx in zip(required_casts, target_indexes):
        if any(
            set(_story_canonical_cast_names(page.get("featured_characters"), names)) == set(cast)
            for page in pages
        ):
            continue

        cast_set = set(cast)

        def _prose_conflicts(page_idx: int, _cast_set: set[str] = cast_set) -> int:
            # Count characters mentioned in prose that are NOT in the forced cast.
            # Lower is better — 0 means the page prose is consistent with this cast.
            prose_chars = set(_story_prompt_plain_names(str(pages[page_idx].get("text", "")), names))
            return len(prose_chars - _cast_set)

        # Rank unused pages by (conflict score, distance from preferred position).
        # This prevents forcing e.g. [Shashi, Dad] onto a page whose prose says "Mom".
        candidates = sorted(
            [i for i in range(len(pages)) if i not in used_indexes],
            key=lambda i: (_prose_conflicts(i), abs(i - preferred_idx)),
        )
        if not candidates:
            break
        idx = candidates[0]

        _rewrite_page_visual_cast(pages[idx], cast, char_anchors)
        used_indexes.add(idx)
        repaired.append((int(pages[idx].get("page", idx + 1)), cast))

    if repaired:
        summary = "; ".join(f"page {page_num}: {', '.join(cast)}" for page_num, cast in repaired)
        print(f"[QuickStory] Repaired character coverage | {summary}")
    return pages


# ─────────────────────────────────────────────────────────────────────────────
# STORY CONTEXT BUILDER
# ─────────────────────────────────────────────────────────────────────────────

def build_story_context(
    q1: str,
    q2: str,
    q3_audience: str,
    q4_tone: str,
    q5_setting: str,
    q6_quirks: list[str],
    q7_journey: str,
    q8_ending: str,
    art_style: str,
    story_prompt: str = "",
    recipient_name: str = "",
    author_name: str = "",
    author_relationship: str = "",
    milestone_text: str = "",
) -> str:
    """Build the canonical story context string used by both story generators."""
    from story_mode.config import ART_STYLE_LABEL_MAP, ART_STYLE_CHOICES
    preset    = settings.AUDIENCE_PRESETS.get(q3_audience, settings.AUDIENCE_PRESETS[settings.AUDIENCE_CHOICES[1]])
    quirk_str = ", ".join(q6_quirks) if q6_quirks else "no specific quirks"
    style_str = settings.ART_STYLE_LABEL_MAP.get(
        art_style, "watercolour and gouache, warm cinematic golden lighting, painterly"
    )

    mentioned     = re.findall(r'@(\w+)', story_prompt) if story_prompt else []
    story_idea_line = f" Story concept: {story_prompt}." if story_prompt else ""
    featured_line   = f" Featured characters: {', '.join(mentioned)}." if mentioned else ""

    if author_name and author_relationship:
        author_line = f" Written by {author_name} ({author_relationship})."
    elif author_name:
        author_line = f" Written by {author_name}."
    elif author_relationship:
        author_line = f" Written by their {author_relationship}."
    else:
        author_line = ""
    recipient_line = (
        f"This story is for {recipient_name} ({q1}). "
        if recipient_name else
        f"This story is for {q1}. "
    )
    milestone_line = f" Occasion milestone: {milestone_text}" if milestone_text else ""

    return (
        f"{recipient_line}"
        f"The occasion or reason: {q2}. "
        f"Audience: {preset['tone_guidance']}. "
        f"Story pacing: {preset.get('pacing', '')}. "
        f"Language style: {preset.get('language', '')}. "
        f"Story shape: {preset.get('story_shape', '')}. "
        f"The emotional tone should be: {q4_tone}. "
        f"The real-life setting: {q5_setting}. "
        f"Character quirks: {quirk_str}. "
        f"The character's inner journey: {q7_journey}. "
        f"How the reader should feel at the end: {q8_ending}. "
        f"Illustration style: {style_str}."
        f"{story_idea_line}{featured_line}{author_line}{milestone_line}"
    )


# ─────────────────────────────────────────────────────────────────────────────
# GPT-4o-mini STORY GENERATION (Quick Mode)
# ─────────────────────────────────────────────────────────────────────────────

async def generate_story_pages(
    characters: list[dict],
    story_context: str,
    num_pages: int = 12,
    audience: str = "",
    voice_mode: str = "",
    char_anchors: dict[str, str] | None = None,
    author_name: str = "",
    author_relationship: str = "",
    author_in_story: bool = False,
    milestone_text: str = "",
    story_prompt: str = "",
) -> list[dict]:
    """
    Generate story pages via GPT-4o-mini (OpenRouter).
    characters: list of dicts with keys: name, role, desc, quirks (+ optional relation)
    Returns list of dicts: {page, title, text, image_prompt}
    """
    import orjson
    char_block = "\n".join(
        f"- {c['name']} ({c.get('role','character')})"
        f" | Relationship: {c.get('relation','') or 'unspecified'}"
        f" | Visual: {c.get('desc','')}"
        f" | Quirks: {c.get('quirks','')}"
        for c in characters
    )
    char_name_list = ", ".join(c["name"] for c in characters)

    if "Kids" in audience:
        audience_rules = (
            "LANGUAGE — CHILD READER:\n"
            "- Sentences: max 8 words each — short, punchy, fun to read aloud\n"
            "- Vocabulary: only words a 5-year-old knows. Zero abstract terms.\n"
            "- Rhythm: bouncy and musical — like a picture book read at bedtime\n"
            "- Sound words required on every page: zoom, splat, whoosh, giggle, crunch, plop\n"
            "- Emotions named plainly: happy, scared, proud, cozy, worried, excited\n"
            "- Every page ends on a safe, reassuring beat — nothing left unresolved at night\n"
            "- At least 2 pages must have something funny or delightfully silly\n"
            "- Final page must feel like a lullaby — soft, warm, eyes getting heavy\n"
            "- Rhyme naturally where it fits — never forced\n"
        )
    elif "Senior" in audience:
        audience_rules = (
            "LANGUAGE — SENIOR READER:\n"
            "- Prose: unhurried and reflective — let each moment breathe fully\n"
            "- Sentences can be longer, layered, with subordinate clauses that carry memory\n"
            "- Sensory detail: textures, smells, quality of light, the weight of familiar objects\n"
            "- Nostalgic undercurrent throughout — always anchored in time and lived experience\n"
            "- Avoid: slang, modern tech references, rushed pacing, irony for irony's sake\n"
            "- Honour the emotional weight of a life fully lived — nothing in this story is trivial\n"
            "- Dialogue: sparse and meaningful — every line said has been thought about for years\n"
            "- Endings feel like earned peace, not resolution — the story settles, it does not solve\n"
        )
    else:
        audience_rules = (
            "LANGUAGE — ADULT READER:\n"
            "- Prose: emotionally layered — subtext over statement at every turn\n"
            "- Sentence rhythm: deliberately varied — short punches AND long flowing lines in the same paragraph\n"
            "- Images: specific and concrete — a chipped mug, not 'a feeling of home'\n"
            "- Dialogue: incomplete, loaded, real — what people say when they mean something else\n"
            "- Internal monologue: raw, contradictory, honest — the reader should recognise themselves\n"
            "- Avoid resolution that arrives too easily — earn every emotional shift\n"
            "- At least 2 pages where what is NOT said is more powerful than what is\n"
            "- The reader should feel they could have written this story themselves\n"
        )

    voice_mode_rules = settings.VOICE_MODES.get(voice_mode, settings.VOICE_MODES[VOICE_MODE_DEFAULT])["prompt"]

    system = settings.PROMPT_STORY_QUICK_SYSTEM.format(
        audience_rules=audience_rules,
        voice_mode_rules=voice_mode_rules
    )

    # Build character visual anchor block and prepend to user message.
    # This locks the permanent physical traits so the LLM uses them consistently
    # in every @Name[...] image prompt tag instead of inventing new details each page.
    anchor_prefix = ""
    if char_anchors:
        anchor_lines = "\n".join(
            f"  \u2022 {name}: {desc}" for name, desc in char_anchors.items()
        )
        anchor_prefix = (
            "CHARACTER VISUAL ANCHORS - these traits come from uploaded reference portraits. "
            "Use them only as identity locks. Do NOT copy face, body, gender, age, or clothing "
            "descriptions into image_prompt text; the image generator receives the portraits separately. "
            "Never deviate from or contradict these references:\n"
            f"{anchor_lines}\n\n"
        )

    # Relationship map — locks each character's relationship to the story so
    # the LLM never swaps or drifts roles between pages.
    relationship_prefix = ""
    relation_lines = "\n".join(
        f"  • {c['name']}: {c.get('relation','')}"
        for c in characters if c.get("relation")
    )
    if relation_lines:
        relationship_prefix = (
            "CHARACTER RELATIONSHIP MAP — each character's relationship to the story is FIXED. "
            "The 'Recipient' is the story's subject and emotional center — the quirks belong to "
            "them alone. Supporting characters act ONLY within their stated relationship "
            "(a brother behaves as a brother, a pet as a pet). Never swap, merge, or drift "
            "these relationships between pages:\n"
            f"{relation_lines}\n\n"
        )

    author_prefix = ""
    if author_name or author_relationship:
        who = author_name or f"the recipient's {author_relationship}"
        rel = f", the recipient's {author_relationship}" if author_name and author_relationship else ""
        presence = (
            f"{who} also appears in the story as a character — keep their narrator voice "
            "and on-page presence consistent."
            if author_in_story else
            "The author does NOT appear in any illustration."
        )
        author_prefix = (
            f"AUTHOR IDENTITY — this story is written by {who}{rel}. "
            f"In first-person voice modes ('From Me To You', 'Our Story', 'Looking Back'), "
            f"the narrating 'I'/'we' IS {who}. {presence}\n\n"
        )

    milestone_prefix = ""
    if milestone_text:
        milestone_prefix = (
            f"OCCASION MILESTONE — {milestone_text} "
            "Weave this milestone naturally into the story text at least twice "
            "(never as a list or a banner — as lived detail), and let the final page "
            "acknowledge it.\n\n"
        )

    visible_text_prefix = (
        "VISIBLE TEXT SAFETY - the `title` and `text` fields are printed on the final book page. "
        "Never put @Name tags, square-bracket visual descriptors, prompt syntax, or image directions "
        "inside `title` or `text`. Use @Name[...] tags ONLY inside `image_prompt`.\n\n"
    )

    _n = len(characters)
    if _n == 1:
        _combo_instruction = (
            f"This story has only one character ({char_name_list}). "
            "Every illustration shows only that character. "
            "Do NOT add strangers, background figures, or unnamed people in any image."
        )
    elif _n == 2:
        _cnames = [c["name"] for c in characters]
        _combo_instruction = (
            f"This story has exactly two characters: {char_name_list}. "
            f"Vary the pages: some pages show {_cnames[0]} alone, some show {_cnames[1]} alone, "
            f"and several pages show both {_cnames[0]} and {_cnames[1]} together — "
            "let story context and emotional beat decide which. "
            "Aim for at least half the pages to feature both characters in the same scene."
        )
    else:
        _cnames = [c["name"] for c in characters]
        _pairs = [
            f"{_cnames[0]} and {_cnames[1]}",
            f"{_cnames[0]} and {_cnames[2]}",
            f"{_cnames[1]} and {_cnames[2]}",
        ]
        _cast_checklist = (
            f"[{_cnames[0]}, {_cnames[1]}], "
            f"[{_cnames[0]}, {_cnames[2]}], "
            f"[{_cnames[1]}, {_cnames[2]}], "
            f"[{_cnames[0]}, {_cnames[1]}, {_cnames[2]}]"
        )
        _combo_instruction = (
            f"This story has exactly three characters: {char_name_list}. "
            "INTERNAL VISUAL COVERAGE PROMPT - do not mention this instruction in title or story text. "
            "Test all three uploaded characters clearly through the page image plan. "
            f"Across the book, several pages must use these exact visible cast combinations in "
            f"`featured_characters` and matching @Name[] tags: {_cast_checklist}. "
            "Vary page compositions naturally based on story context: "
            f"some pages show pairs ({', '.join(_pairs)}), "
            f"some show all three ({', '.join(_cnames)}) together, "
            "and a few may show one character alone at emotional high points. "
            "Never default to solo portraits for every page. "
            "A third visible human is allowed ONLY when it is one of these three exact names. "
            "Never invent a substitute third person, relative, friend, child, stranger, crowd, or background figure."
        )

    character_combo_prefix = (
        "CHARACTER EXCLUSIVITY AND COMPOSITION\n"
        f"ALLOWED CHARACTERS: {char_name_list}. "
        "These are the ONLY human figures permitted in this story. "
        "Do NOT invent, add, or imply any additional people, strangers, extras, "
        "unnamed bystanders, or background figures in ANY illustration. "
        "Every human visible in an image_prompt MUST have an @Name[...] tag — "
        "if it cannot have one, it cannot appear.\n"
        "Never place any allowed character as a small, distant, blurred, faded, translucent, "
        "silhouetted, reflected, portrait-like, memory-like, or background figure. "
        "Every tagged character must be a clear foreground or midground person with a readable face. "
        "Backgrounds must contain scenery and objects only, never human-like shapes or partial people.\n"
        "A page showing THREE people must have exactly THREE @Name[...] tags, all from ALLOWED CHARACTERS. "
        "Never describe untagged humans through words like crowd, bystanders, family, children, friends, or strangers.\n"
        f"{_combo_instruction}\n\n"
    )

    story_concept_prefix = ""
    if (story_prompt or "").strip():
        story_concept_prefix = (
            "USER STORY CONCEPT — HIGHEST PRIORITY\n"
            f"The user has provided this specific story idea: \"{story_prompt.strip()}\"\n"
            "MANDATORY: The plot, events, and incidents of this story MUST be built directly "
            "from this concept. This is the spine of the story. The chips (tone, setting, quirks, "
            "inner journey, ending feel) define HOW the story is told — the emotional colour and "
            "language register — but they do NOT replace or override the user's concept. "
            "If the concept names specific events, scenes, activities, or plot points, those MUST "
            "appear in the story pages. Do NOT ignore this concept and generate a generic emotional "
            "story instead. Do NOT let the chip hierarchy silence the user's actual idea.\n"
            "STAY INSIDE THE CONCEPT — DO NOT INVENT NEW CONTENT:\n"
            "- Use ONLY the locations named or directly implied by the concept. Do NOT invent extra "
            "locations the user never mentioned (e.g. railway stations, airports, bus stops, hospitals, "
            "new cities, beaches). If the concept names two places, the whole story happens across "
            "those places and nowhere else.\n"
            "- Use ONLY the activities named in the concept. Do NOT swap or add activities. If the "
            "concept says box cricket, it is cricket (cricket bat, stumps, tennis/cricket ball) — "
            "never football, soccer, or any other sport. Render the exact named activity, never a "
            "generic substitute.\n"
            "- Do NOT bolt on a dramatic farewell, permanent-separation, or 'last goodbye / never see "
            "each other again' arc unless the user's concept explicitly asks for one. A simple hangout "
            "(meal + game) is an ordinary happy day among friends, not a tearful final parting. The "
            "emotional chips set the MOOD of these real events; they must not add new plot events, "
            "departures, props, or locations of their own.\n"
            "- Keep the page count distributed across the concept's real beats. Do NOT pad with "
            "invented transitional scenes (waiting at a platform, watching someone leave, staring into "
            "the distance) to manufacture emotion.\n\n"
        )

    scene_consistency_prefix = (
        "SCENE LOCATION CONSISTENCY — NON-NEGOTIABLE\n"
        "BEFORE writing page 1, silently plan the full location sequence: decide which pages "
        "cover each real-world place, in order. Commit to that plan and never deviate.\n"
        "Rules — apply to every single page with zero exceptions:\n"
        "1. The `image_prompt` location MUST exactly match the location in that page's `text`. "
        "If text says restaurant → image_prompt shows restaurant interior. "
        "If text says cricket ground → image_prompt shows cricket ground. "
        "If text shows walking/transit → image_prompt shows that street/path. "
        "NEVER show the wrong location.\n"
        "2. Each real-world location is visited in ONE continuous block of pages. "
        "Once the story leaves a location, it NEVER returns to it. "
        "No jumping: restaurant → cricket → restaurant is forbidden.\n"
        "3. CRITICAL — CHARACTER CLOTHING. Characters wear their everyday casual clothes "
        "throughout the ENTIRE book — the same clothes visible in their uploaded reference photos. "
        "They do NOT change into sports uniforms, cricket whites, jerseys, or any special outfit "
        "for any activity. Box cricket is played in casual everyday clothes. "
        "NEVER describe a character in cricket whites, a sports kit, or any uniform. "
        "If a character's image_prompt puts them in cricket whites, the reference photo won't "
        "match and the image model will invent a random stranger — fix it before outputting.\n"
        "4. SELF-CHECK every page before output: "
        "(a) Does my image_prompt show the SAME physical place as my text? "
        "(b) Are all characters wearing their casual everyday clothes, not uniforms? "
        "If either answer is NO, fix the image_prompt before continuing.\n\n"
    )

    user = story_concept_prefix + scene_consistency_prefix + relationship_prefix + author_prefix + milestone_prefix + anchor_prefix + character_combo_prefix + visible_text_prefix + settings.PROMPT_STORY_QUICK_USER.format(
        num_pages=num_pages,
        char_block=char_block,
        story_context=story_context,
        char_name_list=char_name_list
    )

    headers = {
        "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://ghost.app",
        "X-Title": "Ghost Story Engine",
    }
    payload = {
        "model": settings.CHIP_MODEL,  # Use CHIP_MODEL as standard GPT-4o-mini key
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        "temperature": 0.82,
        "max_tokens": 4000,
    }

    async with httpx.AsyncClient(timeout=90) as client:
        resp = await client.post(settings.OPENROUTER_URL, headers=headers, json=payload)
    ct = resp.headers.get("content-type", "")
    if "text/html" in ct or resp.text.lstrip().startswith("<"):
        raise ValueError(f"Story API returned HTML error (HTTP {resp.status_code}): {resp.text[:300]}")
    try:
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        err_text = resp.text.lower()
        if any(w in err_text for w in ["flagged", "moderation", "safety", "nsfw", "policy"]):
            raise SafetyViolationError("Text AI safety filter triggered on prompt.") from exc
        raise

    resp_data = orjson.loads(resp.content)
    raw = resp_data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
    pages = _extract_json_array(raw)
    if not pages:
        raise ValueError(f"Could not parse story JSON. Raw snippet: {raw[:300]}")
    pages = _enforce_quick_character_coverage(pages, characters, char_anchors)
    return pages


# ─────────────────────────────────────────────────────────────────────────────
# GEMINI 3.5 FLASH MULTIMODAL — BEDTIME STORIES
# ─────────────────────────────────────────────────────────────────────────────

async def generate_bedtime_story_pages(
    characters: list[dict],
    char_images_b64: list[str | None],
    story_context: str,
    story_prompt: str = "",
    num_pages: int = 8,
) -> list[dict]:
    """
    Generate bedtime story pages via Gemini 3.5 Flash multimodal (OpenRouter).
    char_images_b64: list parallel to characters — base64 JPEG strings or None.
    Returns list of dicts: {page, title, text, image_prompt}
    """
    import orjson
    char_block     = "\n".join(
        f"- {c['name']} | Appearance: {c.get('appearance', c.get('desc', ''))} | Nature: {c.get('nature', c.get('quirks', ''))}"
        for c in characters
    )
    char_name_list = ", ".join(c["name"] for c in characters)
    story_concept_line = f"\n\nUser's story idea: {story_prompt}" if story_prompt else ""

    system = settings.PROMPT_STORY_BEDTIME_SYSTEM

    user_text = settings.PROMPT_STORY_BEDTIME_USER.format(
        char_block=char_block,
        story_concept_line=story_concept_line,
        story_context=story_context,
        num_pages=num_pages,
        char_name_list=char_name_list
    )

    # Build multimodal content: portrait images first, then instruction text
    content = []
    for char, b64 in zip(characters, char_images_b64):
        if b64:
            clean_b64 = b64.split(",", 1)[1] if "," in b64 else b64
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{clean_b64}"},
            })
            content.append({
                "type": "text",
                "text": f"↑ This is the portrait of {char['name']}. Memorise every visual detail.",
            })

    content.append({"type": "text", "text": user_text})

    headers = {
        "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://ghost.app",
        "X-Title": "Ghost Bedtime Story Engine",
    }
    payload = {
        "model": settings.BEDTIME_STORY_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",   "content": content},
        ],
        "temperature": 0.85,
        "max_tokens": 8192,   # raised from 4000 — Gemini truncated mid-JSON on multi-char stories
    }

    print(f"[BedtimeStory] Sending {sum(1 for c in content if c['type'] == 'image_url')} portrait(s) to {settings.BEDTIME_STORY_MODEL}")
    async with httpx.AsyncClient(timeout=180) as client:
        resp = await client.post(settings.OPENROUTER_URL, headers=headers, json=payload)
    try:
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        err_text = resp.text.lower()
        if any(w in err_text for w in ["flagged", "moderation", "safety", "nsfw", "policy"]):
            raise SafetyViolationError("Text AI safety filter triggered on bedtime story prompt.") from exc
        raise

    resp_data = orjson.loads(resp.content)
    raw = resp_data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
    print(f"[BedtimeStory] Raw response length: {len(raw)} chars")

    pages = _extract_json_array(raw)
    if not pages:
        raise ValueError(
            f"Bedtime story — could not parse JSON from model response. "
            f"Raw snippet: {raw[:400]}"
        )
    return pages

