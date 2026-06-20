"""
pipeline.py — Two completely separate pipelines:

  run_quick_pipeline()   → Quick Mode (GPT-4o-mini + real photos)
  run_bedtime_pipeline() → Bedtime Mode (Gemini multimodal + AI portraits)
"""

from __future__ import annotations
import io
import re
import asyncio
import traceback
import base64
from typing import Callable

from PIL import Image

from story_mode.config import (
    settings,
)
from story_mode.story import build_story_context, generate_story_pages, generate_bedtime_story_pages
from story_mode.images import generate_page_image, compose_page, make_placeholder
from story_mode.utils import pil_to_b64
from story_mode.exceptions import SafetyViolationError
from story_mode.visual_intelligence import (
    analyze as svi_analyze,
    build_behavior_note as svi_build_behavior_note,
    build_page_scene_hints as svi_build_page_scene_hints,
    index_pages as svi_index_pages,
)


async def _enrich_image_prompts_with_visual_intelligence(
    pages: list[dict],
    story_identity: dict,
    gist: str,
    num_uploaded_images: int,
    model: str,
) -> None:
    """
    Classify the story's visual behavior and fold the resulting guidance directly
    into each page's existing image_prompt string, in place. No new fields on any
    page object, no changes to generate_page_image()'s signature — by the time the
    parallel image-generation loop reads page["image_prompt"], the guidance is
    already part of that string.
    """
    story_text = "\n".join(p.get("text", "") for p in pages)
    visual_plan = await svi_analyze(
        story_identity=story_identity,
        story_text=story_text,
        gist=gist or "",
        num_uploaded_images=num_uploaded_images,
        model=model,
    )
    visual_behavior = (visual_plan or {}).get("visual_behavior", "")
    vplan_by_num = svi_index_pages(visual_plan or {})
    behavior_note = svi_build_behavior_note(visual_behavior, visual_plan)
    for page in pages:
        page_hint = svi_build_page_scene_hints(vplan_by_num.get(page.get("page")))
        if behavior_note or page_hint:
            page["image_prompt"] = f"{page.get('image_prompt', '')} {behavior_note}{page_hint}".strip()


# ─────────────────────────────────────────────────────────────────────────────
# HELPER
# ─────────────────────────────────────────────────────────────────────────────

def _decode_and_resize(b64: str, max_px: int = 1024) -> tuple[str, Image.Image]:
    """Decode a base64 JPEG, resize to max_px × max_px, return (resized_b64, pil)."""
    if "," in b64:
        b64 = b64.split(",", 1)[1]
    pil = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
    pil.thumbnail((max_px, max_px), Image.LANCZOS)
    buf = io.BytesIO()
    pil.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode(), pil


def _build_milestone_text(occasion: str, occasion_date: str) -> tuple[str, str]:
    """
    Compute (milestone_text, display_date) for a date-bound occasion.
    Returns ("", "") for non-date-bound occasions, missing/invalid dates,
    or future dates — never raises.
    """
    import datetime
    from utils.date_utils import compute_milestone, format_display_date

    meta = settings.DATE_BOUND_OCCASIONS.get(occasion)
    if not meta or not (occasion_date or "").strip():
        return "", ""
    try:
        original = datetime.date.fromisoformat(occasion_date.strip())
    except ValueError:
        print(f"[QuickMode] Invalid occasion_date {occasion_date!r} — skipping milestone")
        return "", ""

    milestone = compute_milestone(original)
    if milestone is None:
        print(f"[QuickMode] occasion_date {occasion_date!r} is in the future — skipping milestone")
        return "", ""

    noun         = meta.get("milestone_noun", "occasion")
    years        = milestone["years"]
    ordinal      = milestone["ordinal"]
    display_date = format_display_date(milestone["next_occurrence"])

    if years < 1:
        text = f"This story marks their {noun}."
    elif noun == "birthday":
        text = f"This story marks their {ordinal} birthday — they are turning {years}."
    elif noun == "anniversary":
        text = f"This story marks their {ordinal} anniversary — {years} years together."
    else:
        text = f"This story marks the {ordinal} anniversary of their {noun}."
    return text, display_date


def _build_quick_character_anchor(character: dict) -> str:
    desc = (character.get("desc") or "").strip()
    if desc:
        return desc

    relation = (character.get("relation") or "").strip()
    role = (character.get("role") or "").strip()
    context_bits = []
    if relation:
        context_bits.append(f"story relation: {relation}")
    if role:
        context_bits.append(f"role: {role}")
    context = f" ({'; '.join(context_bits)})" if context_bits else ""
    return (
        "appearance is defined by the attached reference image; preserve face, hair, "
        "skin tone, build, apparent age, gender presentation, clothing category, "
        f"outfit cues, and overall identity from that reference{context}"
    )


def _split_recipient_names(value: str) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for part in (value or "").split(","):
        name = part.strip()
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        names.append(name)
    return names


# ─────────────────────────────────────────────────────────────────────────────
# QUICK MODE PIPELINE
# ─────────────────────────────────────────────────────────────────────────────

async def run_quick_pipeline(
    # ── Story configuration (Steps 0–9) ──────────────────────────────────────
    occasion: str,
    q1: str,
    q2: str,
    q3_audience: str,
    q4_tone: str,
    q5_setting: str,
    q6_quirks: list[str],
    q7_journey: str,
    q8_ending: str,
    art_style: str,
    voice_mode: str | None = None,
    story_prompt: str = "",
    recipient_name: str = "",
    # ── Author identity + occasion date (optional) ────────────────────────────
    author_name: str = "",
    author_relationship: str = "",
    author_in_story: bool = False,
    occasion_date: str = "",
    # ── Characters (Step 10) — real photos as base64 ─────────────────────────
    characters_input: list[dict] | None = None,
    num_pages: int | None = None,
    # ── Progress callback ─────────────────────────────────────────────────────
    progress_callback: Callable[[float, str], None] | None = None,
) -> list[str]:
    """
    Quick Mode — Personalized emotional storybook.

    characters_input: list of dicts:
        { name, role, desc, quirks, image_b64, relation }
        image_b64 = base64-encoded JPEG of the real character photo
        relation  = "Recipient", "Author", or a supporting relation ("her brother")

    Returns: list of base64 JPEG strings, one per composed page.
    Raises: ValueError on fatal errors.
    """
    def _p(frac: float, msg: str):
        if progress_callback:
            progress_callback(frac, msg)

    characters_input = characters_input or []
    voice_mode = voice_mode or settings.VOICE_MODE_DEFAULT

    # ── Occasion fast-path auto-fill ──────────────────────────────────────────
    if (
        occasion
        and occasion != "✨  Just love"
        and settings.OCCASION_MAP.get(occasion)
    ):
        auto_q1, auto_q2, auto_q4 = settings.OCCASION_MAP[occasion]
        q1      = q1      or auto_q1
        q2      = q2      or auto_q2
        q4_tone = q4_tone or auto_q4

    # ── Validate all required steps ───────────────────────────────────────────
    missing = []
    if not q1:                                missing.append("q1 — Who is this story for?")
    if not q2:                                missing.append("q2 — What is the reason?")
    if not q3_audience:                       missing.append("q3_audience — Who will read it?")
    if not q4_tone:                           missing.append("q4_tone — Emotional tone")
    if not q5_setting:                        missing.append("q5_setting — Real-life setting")
    if not q6_quirks or len(q6_quirks) == 0: missing.append("q6_quirks — At least 1 quirk")
    if not q7_journey:                        missing.append("q7_journey — Inner journey")
    if not q8_ending:                         missing.append("q8_ending — How it ends")
    if not art_style:                         missing.append("art_style — Illustration style")
    if missing:
        raise ValueError(f"Quick Mode — missing required fields:\n" + "\n".join(f"  • {m}" for m in missing))

    if len(q6_quirks) > 3:
        q6_quirks = q6_quirks[:3]

    # ── Validate characters ───────────────────────────────────────────────────
    active = [c for c in characters_input if c.get("image_b64")]
    if not active:
        raise ValueError(
            "Quick Mode requires at least one character photo (image_b64). "
            "Upload a real photo of the person this story is about."
        )

    recipient_name = (recipient_name or "").strip()
    author_name = (author_name or "").strip()
    recipient_name_parts = _split_recipient_names(recipient_name)
    recipient_tags = [
        (c.get("name") or "").strip()
        for c in active
        if (c.get("relation") or "").strip().lower() == "recipient"
    ]
    if not recipient_tags:
        raise ValueError(
            "Quick Mode needs at least one mapped Recipient character. "
            "Ask who the story is for and map uploaded character(s) as Recipient."
        )
    if recipient_name_parts and {name.casefold() for name in recipient_name_parts} != {
        name.casefold() for name in recipient_tags
    }:
        raise ValueError(
            "recipient_name does not match the uploaded characters mapped as Recipient."
        )

    if author_in_story:
        active_names = {(c.get("name") or "").strip().lower() for c in active}
        if author_name.lower() not in active_names:
            raise ValueError(
                f"author_in_story is true but no uploaded character photo matches "
                f"author_name={author_name!r}. Upload the author's photo or set author_in_story=false."
            )

    # ── Resolve presets ───────────────────────────────────────────────────────
    preset       = settings.AUDIENCE_PRESETS.get(q3_audience, settings.AUDIENCE_PRESETS[settings.AUDIENCE_CHOICES[1]])
    num_pages    = num_pages or preset["pages"]
    style_prompt = settings.ART_STYLE_LABEL_MAP.get(art_style, settings.ART_STYLE_LABEL_MAP[settings.ART_STYLE_CHOICES[0]])
    milestone_text, display_date = _build_milestone_text(occasion, occasion_date)
    if milestone_text:
        print(f"[QuickMode] Milestone: {milestone_text} ({display_date})")
    recipient_display_name = recipient_name or ", ".join(recipient_tags)
    primary_recipient_name = recipient_tags[0]
    story_ctx    = build_story_context(
        q1, q2, q3_audience, q4_tone, q5_setting,
        q6_quirks, q7_journey, q8_ending, art_style,
        story_prompt=story_prompt or "",
        recipient_name=recipient_display_name,
        author_name=author_name,
        author_relationship=author_relationship,
        milestone_text=milestone_text,
    )

    # ── Build character list + encode photos ──────────────────────────────────
    characters: list[dict] = []
    char_b64s:  list[str]  = []
    char_b64_map: dict[str, str] = {}
    quirk_list = q6_quirks or []

    # The Recipient is the story's subject: first character tagged "recipient",
    # else the first character. Quirks attach to the Recipient only.
    recipient_idx = next(
        (i for i, c in enumerate(active)
         if (c.get("relation") or "").strip().lower() == "recipient"),
        0,
    )

    for i, c in enumerate(active):
        name     = (c.get("name") or "").strip() or f"Character {i+1}"
        desc     = (c.get("desc") or "").strip()
        relation = (c.get("relation") or "").strip()
        if author_in_story and name.lower() == author_name.lower() and not relation:
            relation = "Author"
        if i == recipient_idx and not relation:
            relation = "Recipient"

        rel_low = relation.lower()
        if rel_low == "recipient":
            derived_role, quirks_str = "Hero", ", ".join(quirk_list)
        elif rel_low == "author":
            derived_role, quirks_str = "Narrator", ""
        else:
            derived_role = f"Supporting — {relation}" if relation else "Supporting"
            quirks_str   = ""

        role = (c.get("role") or "").strip() or derived_role
        characters.append({"name": name, "role": role, "relation": relation, "desc": desc, "quirks": quirks_str})
        b64_resized, _ = _decode_and_resize(c["image_b64"])
        char_b64s.append(b64_resized)
        char_b64_map[name] = b64_resized
        print(f"[QuickMode/Char {i+1}] {name} ({role} | {relation or 'no relation'}) | {len(b64_resized)//1024} KB")

    # ── Build fixed character visual anchors ──────────────────────────────────
    char_anchors: dict[str, str] = {
        c["name"]: _build_quick_character_anchor(c) for c in characters
    }
    if char_anchors:
        print(f"[QuickMode] Visual anchors set for: {list(char_anchors.keys())}")

    # ── Story text ────────────────────────────────────────────────────────────
    _p(0.05, "Writing your story…")
    try:
        pages = await generate_story_pages(
            characters    = characters,
            story_context = story_ctx,
            num_pages     = num_pages,
            audience      = q3_audience or "",
            voice_mode    = voice_mode or settings.VOICE_MODE_DEFAULT,
            char_anchors  = char_anchors,
            author_name   = author_name,
            author_relationship = author_relationship,
            author_in_story = author_in_story,
            milestone_text  = milestone_text,
            story_prompt    = story_prompt or "",
        )
        print(f"[QuickMode] {len(pages)} pages generated")
    except Exception as e:
        raise ValueError(f"Quick Mode story writing failed: {e}") from e

    await _enrich_image_prompts_with_visual_intelligence(
        pages=pages,
        story_identity={
            "mode": "quick",
            "subject": primary_recipient_name,
            "relationship": author_relationship,
            "tone": [q4_tone] if q4_tone else [],
        },
        gist=story_ctx,
        num_uploaded_images=len(characters),
        model=settings.CHIP_MODEL,
    )

    # ── Page images (parallel) ────────────────────────────────────────────────
    total  = len(pages)
    _abort = asyncio.Event()

    async def _generate_one_quick(page: dict) -> tuple[int, str]:
        if _abort.is_set():
            raise SafetyViolationError("Generation aborted — safety flag on another page.")
        pn = page["page"]
        styled_scene = f"{style_prompt} | {page['image_prompt']}"
        composed = None
        last_err = None
        for attempt in range(1, 4):
            try:
                bg = await generate_page_image(
                    scene_prompt     = styled_scene,
                    char_b64_list    = char_b64s,
                    title            = page["title"],
                    body             = page["text"],
                    page_num         = pn,
                    total_pages      = total,
                    art_style_prompt = style_prompt,
                    char_anchors     = char_anchors,
                    char_b64_map     = char_b64_map,
                    abort_event      = _abort,
                    recipient_name   = primary_recipient_name,
                    scene_cast_names = page.get("featured_characters"),
                    use_cover_style_reference_lock = True,
                    preserve_full_appearance = True,
                )
                composed = compose_page(bg, page_num=pn)
                break
            except SafetyViolationError as e:
                _abort.set()
                print(f"[QuickMode/Page {pn}] ⚠ FLAGGED: {e}")
                raise
            except Exception as e:
                last_err = e
                if attempt < 3:
                    print(f"[QuickMode/Page {pn}] Attempt {attempt} failed: {e} — retrying in 5s…")
                    await asyncio.sleep(5)
                else:
                    print(f"[QuickMode/Page {pn}] All 3 attempts failed:\n{traceback.format_exc()}")
        if composed is None:
            composed = make_placeholder(pn, reason=str(last_err))
        return pn, pil_to_b64(composed)

    _p(0.1, f"Painting {total} pages in parallel…")
    raw = await asyncio.gather(*[_generate_one_quick(p) for p in pages], return_exceptions=True)

    safety_error: SafetyViolationError | None = None
    result: list[tuple[int, str]] = []
    done = 0
    for r in raw:
        if isinstance(r, SafetyViolationError):
            if safety_error is None:
                safety_error = r
        elif isinstance(r, Exception):
            pass
        else:
            pn, b64 = r
            result.append((pn, b64))
            done += 1
            _p(0.1 + done / total * 0.85, f"Page {pn} done ({done}/{total})…")
    if safety_error:
        raise safety_error

    result.sort(key=lambda x: x[0])
    _p(1.0, "Your book is ready!")
    return [b64 for _, b64 in result]


# ─────────────────────────────────────────────────────────────────────────────
# BEDTIME MODE PIPELINE
# ─────────────────────────────────────────────────────────────────────────────

async def run_bedtime_pipeline(
    # ── Characters — AI-generated portraits ──────────────────────────────────
    characters_input: list[dict],
    # ── Story idea prompt (supports @CharacterName mentions) ─────────────────
    story_prompt: str = "",
    # ── Art style for illustrations ───────────────────────────────────────────
    bedtime_art_style: str | None = None,
    num_pages: int | None = None,
    # ── Progress callback ─────────────────────────────────────────────────────
    progress_callback: Callable[[float, str], None] | None = None,
) -> list[str]:
    """
    Bedtime Mode — Kids bedtime adventure.

    characters_input: list of dicts:
        { name, appearance, nature, image_b64 }
        image_b64 = base64 JPEG of the AI-generated portrait (from /bedtime/portrait/*)

    story_prompt: free-text story idea, e.g. "@Lohii finds a dragon"
    bedtime_art_style: one of the 3 bedtime art style keys

    Returns: list of base64 JPEG strings, one per composed page.
    Raises: ValueError on fatal errors.
    """
    def _p(frac: float, msg: str):
        if progress_callback:
            progress_callback(frac, msg)

    # ── Validate ──────────────────────────────────────────────────────────────
    if not characters_input:
        raise ValueError(
            "Bedtime Mode requires at least one character. "
            "Create characters via POST /bedtime/portrait/generate first."
        )
    active = [c for c in characters_input if c.get("image_b64")]
    if not active:
        raise ValueError(
            "Each character must have an image_b64 (AI-generated portrait). "
            "Use POST /bedtime/portrait/generate to create portraits first."
        )

    # ── All story params are fixed defaults for bedtime kids context ──────────
    Q1          = "My child"
    Q2          = "I want to create a magical bedtime adventure"
    Q3_AUDIENCE = settings.AUDIENCE_CHOICES[0]   # 👶 Kids
    Q4_TONE     = "Magical and wonder-filled"
    Q5_SETTING  = "A magical enchanted world at night"
    Q6_QUIRKS   = ["Always curious", "Loves adventure", "Has a kind heart"]
    Q7_JOURNEY  = "They discover their inner courage"
    Q8_ENDING   = "Wrapped in warmth and wonder"
    ART_STYLE   = bedtime_art_style or settings.BEDTIME_ART_STYLE_DEFAULT

    num_pages    = num_pages or 8
    style_prompt = settings.BEDTIME_ART_STYLES.get(ART_STYLE, settings.BEDTIME_ART_STYLES[settings.BEDTIME_ART_STYLE_DEFAULT])
    story_ctx    = build_story_context(
        Q1, Q2, Q3_AUDIENCE, Q4_TONE, Q5_SETTING,
        Q6_QUIRKS, Q7_JOURNEY, Q8_ENDING, ART_STYLE,
        story_prompt=story_prompt or "",
    )

    # ── Build character lists ─────────────────────────────────────────────────
    characters:    list[dict] = []
    char_b64s:     list[str]  = []
    portrait_b64s: list[str]  = []
    char_b64_map:  dict[str, str] = {}

    for i, c in enumerate(active[:3]):
        name       = (c.get("name") or "").strip() or f"Character {i+1}"
        appearance = c.get("appearance", "")
        nature     = c.get("nature", "")
        characters.append({
            "name":       name,
            "role":       "Hero" if i == 0 else "Sidekick",
            "desc":       appearance,
            "appearance": appearance,
            "nature":     nature,
            "quirks":     "",
        })
        b64_resized, _ = _decode_and_resize(c["image_b64"])
        char_b64s.append(b64_resized)
        portrait_b64s.append(b64_resized)
        char_b64_map[name] = b64_resized
        print(f"[BedtimeMode/Char {i+1}] {name} | {len(b64_resized)//1024} KB")

    # ── Build character visual anchors from appearance descriptions ───────────
    char_anchors: dict[str, str] = {
        c["name"]: c["appearance"] for c in characters if c.get("appearance")
    }
    if char_anchors:
        print(f"[BedtimeMode] Visual anchors set for: {list(char_anchors.keys())}")

    # All characters are always passed to Gemini — the story_prompt is a concept,
    # not a character whitelist. The cover already shows all characters correctly
    # because it uses char_b64_map directly; inner pages must do the same.
    gem_chars, gem_b64s = characters, portrait_b64s

    # ── Story text (Gemini 3.5 Flash multimodal) ──────────────────────────────
    _p(0.05, "Writing your bedtime story…")
    try:
        pages = await generate_bedtime_story_pages(
            characters      = gem_chars,
            char_images_b64 = gem_b64s,
            story_context   = story_ctx,
            story_prompt    = story_prompt or "",
            num_pages       = num_pages,
        )
        print(f"[BedtimeMode] {len(pages)} pages generated")
    except Exception as e:
        raise ValueError(f"Bedtime Mode story writing failed: {e}") from e

    await _enrich_image_prompts_with_visual_intelligence(
        pages=pages,
        story_identity={
            "mode": "bedtime",
            "subject": characters[0]["name"] if characters else "",
            "relationship": "",
            "tone": [Q4_TONE],
        },
        gist=story_ctx,
        num_uploaded_images=len(characters),
        model=settings.CHIP_MODEL,
    )

    # ── Page images (parallel) ────────────────────────────────────────────────
    total  = len(pages)
    _abort = asyncio.Event()

    async def _generate_one_bedtime(page: dict) -> tuple[int, str]:
        if _abort.is_set():
            raise SafetyViolationError("Generation aborted — safety flag on another page.")
        pn = page["page"]
        styled_scene = f"{style_prompt} | {page['image_prompt']}"
        composed = None
        last_err = None
        for attempt in range(1, 4):
            try:
                bg = await generate_page_image(
                    scene_prompt     = styled_scene,
                    char_b64_list    = char_b64s,
                    title            = page["title"],
                    body             = page["text"],
                    page_num         = pn,
                    total_pages      = total,
                    art_style_prompt = style_prompt,
                    char_anchors     = char_anchors,
                    char_b64_map     = char_b64_map,
                    abort_event      = _abort,
                )
                composed = compose_page(bg, page_num=pn)
                break
            except SafetyViolationError as e:
                _abort.set()
                print(f"[BedtimeMode/Page {pn}] ⚠ FLAGGED: {e}")
                raise
            except Exception as e:
                last_err = e
                if attempt < 3:
                    print(f"[BedtimeMode/Page {pn}] Attempt {attempt} failed: {e} — retrying in 5s…")
                    await asyncio.sleep(5)
                else:
                    print(f"[BedtimeMode/Page {pn}] All 3 attempts failed:\n{traceback.format_exc()}")
        if composed is None:
            composed = make_placeholder(pn, reason=str(last_err))
        return pn, pil_to_b64(composed)

    _p(0.1, f"Painting {total} pages in parallel…")
    raw = await asyncio.gather(*[_generate_one_bedtime(p) for p in pages], return_exceptions=True)

    safety_error: SafetyViolationError | None = None
    result: list[tuple[int, str]] = []
    done = 0
    for r in raw:
        if isinstance(r, SafetyViolationError):
            if safety_error is None:
                safety_error = r
        elif isinstance(r, Exception):
            pass
        else:
            pn, b64 = r
            result.append((pn, b64))
            done += 1
            _p(0.1 + done / total * 0.85, f"Page {pn} done ({done}/{total})…")
    if safety_error:
        raise safety_error

    result.sort(key=lambda x: x[0])
    _p(1.0, "Your bedtime book is ready!")
    return [b64 for _, b64 in result]
