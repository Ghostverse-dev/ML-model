"""
images.py - Page image generation and composition via RunPod.
Ports generate_page_image() and compose_page() from bedtime-story.py.
"""

from __future__ import annotations

import asyncio
import base64
import io
import re
import textwrap
import traceback

import httpx
import orjson
from PIL import Image

TARGET_W   = 4800  # final output width  (16 inches × 300 DPI)
TARGET_H   = 2400  # final output height ( 8 inches × 300 DPI)
TARGET_DPI = 300

from story_mode.config import settings
from story_mode.exceptions import SafetyViolationError
from story_mode.utils import pil_to_b64


BRACKETED_CHAR_PATTERN = re.compile(r"@([A-Za-z][A-Za-z0-9 _-]*?)\[([^\]]*)\]")
BARE_CHAR_PATTERN = re.compile(r"@([A-Za-z][A-Za-z0-9_-]*)")
UNTAGGED_HUMAN_NOUN_PATTERN = re.compile(
    r"\b(?:(?:small|tiny|distant|far|blurred|faded|translucent|shadowy|silhouetted|"
    r"background|memory|memory-like|reflected|partial|unnamed|extra|random)\s+){0,5}"
    r"(?:girl|girls|boy|boys|woman|women|man|men|person|people|child|children|"
    r"family|families|couple|couples|bystander|bystanders|stranger|strangers|"
    r"passerby|passersby|crowd|crowds|silhouette|silhouettes|figure|figures)\b(?!['’]s)",
    re.IGNORECASE,
)


def _normalize_name(name: str) -> str:
    return " ".join((name or "").strip().lower().split())


def _slug_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", _normalize_name(name))


def _extract_scene_character_tags(scene_prompt: str) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    occupied: list[tuple[int, int]] = []

    def add_name(raw_name: str) -> None:
        cleaned = " ".join((raw_name or "").strip().split())
        norm = _normalize_name(cleaned)
        if not norm or norm in seen:
            return
        seen.add(norm)
        tags.append(cleaned)

    for match in BRACKETED_CHAR_PATTERN.finditer(scene_prompt):
        occupied.append((match.start(), match.end()))
        add_name(match.group(1))

    def overlaps(start: int, end: int) -> bool:
        return any(not (end <= left or start >= right) for left, right in occupied)

    for match in BARE_CHAR_PATTERN.finditer(scene_prompt):
        if overlaps(match.start(), match.end()):
            continue
        add_name(match.group(1))

    return tags


def _build_name_lookup(char_b64_map: dict[str, str]) -> tuple[dict[str, str], dict[str, str], dict[str, list[str]]]:
    by_norm: dict[str, str] = {}
    by_slug: dict[str, str] = {}
    by_first: dict[str, list[str]] = {}

    for full_name in char_b64_map:
        norm = _normalize_name(full_name)
        if not norm:
            continue
        by_norm[norm] = full_name
        by_slug[_slug_name(full_name)] = full_name
        by_first.setdefault(norm.split()[0], []).append(full_name)

    return by_norm, by_slug, by_first


def _candidate_from_lookup(
    raw_name: str,
    by_norm: dict[str, str],
    by_slug: dict[str, str],
    by_first: dict[str, list[str]],
) -> str | None:
    norm = _normalize_name(raw_name)
    candidate = by_norm.get(norm) or by_slug.get(_slug_name(raw_name))
    if not candidate and norm:
        first_matches = by_first.get(norm.split()[0], [])
        if len(first_matches) == 1:
            candidate = first_matches[0]
    return candidate


def _resolve_scene_character_names(scene_prompt: str, char_b64_map: dict[str, str] | None) -> list[str]:
    if not char_b64_map:
        return []

    by_norm, by_slug, by_first = _build_name_lookup(char_b64_map)
    resolved: list[str] = []
    seen: set[str] = set()

    def push(candidate: str | None) -> None:
        if not candidate or candidate in seen:
            return
        seen.add(candidate)
        resolved.append(candidate)

    for raw_name in _extract_scene_character_tags(scene_prompt):
        push(_candidate_from_lookup(raw_name, by_norm, by_slug, by_first))

    if resolved:
        return resolved

    scene_lower = scene_prompt.lower()
    for full_name in char_b64_map:
        norm = _normalize_name(full_name)
        first = norm.split()[0] if norm else ""
        if norm and norm in scene_lower:
            push(full_name)
        elif first and len(by_first.get(first, [])) == 1 and re.search(rf"\b{re.escape(first)}\b", scene_lower):
            push(full_name)

    return resolved


def _resolve_cast_character_names(
    scene_cast_names: list[str] | str | None,
    char_b64_map: dict[str, str] | None,
) -> list[str]:
    if not scene_cast_names or not char_b64_map:
        return []

    if isinstance(scene_cast_names, str):
        raw_names = re.split(r"\s*(?:,|/|\||&|\+|\band\b)\s*", scene_cast_names)
    else:
        raw_names = [str(name) for name in scene_cast_names]

    by_norm, by_slug, by_first = _build_name_lookup(char_b64_map)
    resolved: list[str] = []
    seen: set[str] = set()
    for raw_name in raw_names:
        candidate = _candidate_from_lookup(raw_name, by_norm, by_slug, by_first)
        if candidate and candidate not in seen:
            seen.add(candidate)
            resolved.append(candidate)
    return resolved


def _sanitize_scene_character_tags(scene_prompt: str, char_b64_map: dict[str, str] | None) -> str:
    """
    Keep only approved character tags in the final image prompt.

    Unknown @Name[...] tags are replaced before RunPod sees them, because an
    unbound tag can otherwise become a random visible person.
    """
    if not scene_prompt or not char_b64_map:
        return scene_prompt

    by_norm, by_slug, by_first = _build_name_lookup(char_b64_map)

    def canonical(raw_name: str) -> str | None:
        return _candidate_from_lookup(raw_name, by_norm, by_slug, by_first)

    def bracketed_replacement(match: re.Match) -> str:
        name = canonical(match.group(1))
        if not name:
            return "no extra person"
        details = re.sub(r"\s+", " ", match.group(2) or "").strip()
        return f"@{name}[{details}]"

    cleaned = BRACKETED_CHAR_PATTERN.sub(bracketed_replacement, scene_prompt)

    def bare_replacement(match: re.Match) -> str:
        name = canonical(match.group(1))
        return f"@{name}" if name else "no extra person"

    cleaned = BARE_CHAR_PATTERN.sub(bare_replacement, cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _sanitize_untagged_human_nouns(scene_prompt: str, char_b64_map: dict[str, str] | None) -> str:
    """
    Remove untagged human hints that can become random background characters.

    Approved @Name[...] spans are preserved exactly; only free-floating nouns such
    as "background girl" or "distant silhouette" are neutralized.
    """
    if not scene_prompt or not char_b64_map:
        return scene_prompt

    def clean_segment(segment: str) -> str:
        protected = segment.replace("no extra person", "__NO_EXTRA_PERSON__")
        protected = UNTAGGED_HUMAN_NOUN_PATTERN.sub("empty background scenery", protected)
        return protected.replace("__NO_EXTRA_PERSON__", "no extra person")

    pieces: list[str] = []
    last = 0
    for match in BRACKETED_CHAR_PATTERN.finditer(scene_prompt):
        pieces.append(clean_segment(scene_prompt[last:match.start()]))
        pieces.append(match.group(0))
        last = match.end()
    pieces.append(clean_segment(scene_prompt[last:]))

    return re.sub(r"\s+", " ", "".join(pieces)).strip()


def _sanitize_scene_to_visible_cast(
    scene_prompt: str,
    visible_names: list[str],
    char_b64_map: dict[str, str] | None,
) -> str:
    """
    Remove allowed-but-not-visible character mentions from a page scene.

    `featured_characters` is the page cast source of truth. If the prose still
    mentions another uploaded character, keep that person off canvas instead of
    letting the image model invent a random substitute.
    """
    if not scene_prompt or not visible_names or not char_b64_map:
        return scene_prompt

    visible = set(visible_names)
    by_norm, by_slug, by_first = _build_name_lookup(char_b64_map)

    def canonical(raw_name: str) -> str | None:
        return _candidate_from_lookup(raw_name, by_norm, by_slug, by_first)

    def bracketed_replacement(match: re.Match) -> str:
        name = canonical(match.group(1))
        if not name or name not in visible:
            return "empty background scenery"
        details = re.sub(r"\s+", " ", match.group(2) or "").strip()
        return f"@{name}[{details}]"

    cleaned = BRACKETED_CHAR_PATTERN.sub(bracketed_replacement, scene_prompt)

    def bare_replacement(match: re.Match) -> str:
        name = canonical(match.group(1))
        if not name or name not in visible:
            return "empty background scenery"
        return f"@{name}"

    cleaned = BARE_CHAR_PATTERN.sub(bare_replacement, cleaned)

    hidden_names = [name for name in char_b64_map if name not in visible]
    if hidden_names:
        first_name_counts: dict[str, int] = {}
        for name in char_b64_map:
            norm = _normalize_name(name)
            if norm:
                first_name_counts[norm.split()[0]] = first_name_counts.get(norm.split()[0], 0) + 1

        def clean_segment(segment: str) -> str:
            cleaned_segment = segment
            for name in hidden_names:
                cleaned_segment = re.sub(
                    rf"\b{re.escape(name)}\b",
                    "empty background scenery",
                    cleaned_segment,
                    flags=re.IGNORECASE,
                )
                norm = _normalize_name(name)
                first = norm.split()[0] if norm else ""
                if first and first_name_counts.get(first) == 1:
                    cleaned_segment = re.sub(
                        rf"\b{re.escape(first)}\b",
                        "empty background scenery",
                        cleaned_segment,
                        flags=re.IGNORECASE,
                    )
            return cleaned_segment

        pieces: list[str] = []
        last = 0
        for match in BRACKETED_CHAR_PATTERN.finditer(cleaned):
            pieces.append(clean_segment(cleaned[last:match.start()]))
            pieces.append(match.group(0))
            last = match.end()
        pieces.append(clean_segment(cleaned[last:]))
        cleaned = "".join(pieces)

    return re.sub(r"\s+", " ", cleaned).strip()


def _visible_cast_scene_prefix(visible_names: list[str]) -> str:
    if not visible_names:
        return ""
    if len(visible_names) == 1:
        return f"A clear medium shot of {visible_names[0]} as the only human figure."
    if len(visible_names) == 2:
        return (
            f"A clear medium two-shot of {visible_names[0]} and {visible_names[1]} together; "
            "only these two human figures are visible."
        )
    return (
        f"A clear medium group shot of {', '.join(visible_names[:-1])}, and {visible_names[-1]} together; "
        f"only these {len(visible_names)} human figures are visible, "
        "each shown with a large, clearly readable face in the foreground."
    )


def _build_character_reference_note(
    resolved_names: list[str],
    page_anchors: dict[str, str],
    fallback_all: bool = False,
) -> str:
    if not resolved_names:
        return (
            "FULL CHARACTER DESIGN REFERENCE: The attached reference portraits are the sole source of truth. "
            "Reproduce each named character exactly as shown. Never duplicate one person's face onto another body. "
            "Never blend identities. Never invent a replacement character."
        )

    lines = []
    for idx, name in enumerate(resolved_names, start=1):
        anchor = (page_anchors.get(name) or "").strip()
        anchor_text = f" Locked traits: {anchor}." if anchor else ""
        lines.append(f"- Reference image {idx} belongs ONLY to {name}.{anchor_text}")

    if len(resolved_names) > 1:
        subject_line = (
            f"Render EXACTLY these {len(resolved_names)} named characters in this page: {', '.join(resolved_names)}. "
        )
    else:
        order_note = ""
        subject_line = f"Render EXACTLY this named character in this page: {resolved_names[0]}. "

    if len(resolved_names) > 1:
        labels = ["FIRST", "SECOND", "THIRD"]
        order_note = "".join(
            f"The {labels[idx] if idx < len(labels) else f'#{idx + 1}'} character named "
            f"({name}) must be drawn using Reference image {idx + 1} ONLY. "
            for idx, name in enumerate(resolved_names)
        )
        order_note += "Their faces are different people - never blend, average, or swap them. "

    fallback_line = (
        "The scene-to-reference match was inferred from the prompt text, so be extra strict about name binding. "
        if fallback_all
        else ""
    )
    return (
        "CHARACTER-TO-REFERENCE BINDING - obey this exactly.\n"
        + "\n".join(lines)
        + "\n"
        + order_note
        + subject_line
        + "Never swap, duplicate, average, merge, or remix identities between reference images. "
        + "If two characters appear together, they must remain visibly different people. "
        + "Copy each person's face, hair, skin tone, build, apparent age, gender presentation, clothing category, outfit cues, and other locked traits from their own reference image only. "
        + "Do not use one person's face for a second character. "
        + "Do not invent a generic person when a named character is present. "
        + "If three characters are present, Reference image 3 is mandatory for the third named character; never replace it with a generic extra. "
        + "Never render a named character as a tiny, distant, blurred, faded, reflected, silhouetted, or background figure; make every visible named face clear and recognisable. "
        + "Ignore any scene wording that asks for unnamed people, strangers, crowds, background figures, or extra companions. "
        + fallback_line
    )


def _build_cover_style_character_reference_note(
    resolved_names: list[str],
    page_anchors: dict[str, str],
    preserve_full_appearance: bool = False,
) -> str:
    if not resolved_names:
        return (
            "FULL CHARACTER REFERENCE LOCK: The attached reference portraits are the sole source of truth. "
            "Show every attached character and no others. Never invent replacement characters."
        )

    char_count = len(resolved_names)
    names_text = ", ".join(resolved_names)
    lines = []
    for idx, name in enumerate(resolved_names, start=1):
        anchor = (page_anchors.get(name) or "").strip()
        anchor_text = f" Locked traits: {anchor}." if anchor else ""
        lines.append(f"- Reference image {idx} belongs ONLY to {name}.{anchor_text}")

    if preserve_full_appearance:
        appearance_lock = (
            "Reproduce each character EXACTLY as shown in their portrait: same face, skin tone, eye shape, "
            "hair colour and style, outfit, colours, accessories, build, apparent age, gender presentation, "
            "clothing category, and other visible details. "
            "Do not change any part of the character's appearance. "
        )
    else:
        appearance_lock = (
            "You MUST reproduce the exact face of each character from their portrait: same skin tone, eye shape, "
            "nose, jaw structure, hair colour, hair texture, apparent age, gender presentation, and build. Ignore the outfit shown in the portrait when "
            "the scene asks for different clothing. "
        )

    labels = ["FIRST", "SECOND", "THIRD"]
    order_note = " ".join(
        f"The {labels[idx] if idx < len(labels) else f'#{idx + 1}'} named character ({name}) maps to Reference image {idx + 1} ONLY."
        for idx, name in enumerate(resolved_names)
    )

    return (
        "FULL CHARACTER REFERENCE LOCK - use the same character handling as cover and back cover generation.\n"
        f"There are EXACTLY {char_count} reference portrait(s) attached: {names_text}.\n"
        f"Show ALL {char_count} character(s) in this page and NO others.\n"
        + "\n".join(lines)
        + "\n"
        + order_note
        + "\n"
        + appearance_lock
        + "The character must be immediately recognisable as the same person from their portrait. "
        + "Never swap, duplicate, average, merge, or remix identities between reference images. "
        + "Do not invent a new face. Do not use a generic face. "
        + f"STRICT COUNT: Show EXACTLY {char_count} character(s) - no more, no fewer. "
        + "Do NOT add any extra characters, background people, crowds, or animals to the scene. "
        + "Do NOT place any named character as a tiny, distant, blurred, faded, reflected, silhouetted, translucent, memory-like, or background figure; every named face must be clear, readable, and copied from its own reference image. "
        + "If three characters are present, the third character must be the person from Reference image 3, not a random substitute. "
        + "If scene text conflicts with a portrait's gender presentation, age, build, outfit category, or visible identity, obey the portrait. "
    )


def _resolve_page_character_refs(
    scene_prompt: str,
    char_b64_list: list[str],
    char_b64_map: dict[str, str] | None = None,
    char_anchors: dict[str, str] | None = None,
    recipient_name: str = "",
    scene_cast_names: list[str] | str | None = None,
    force_all_character_refs: bool = False,
    use_cover_style_reference_lock: bool = False,
    preserve_full_appearance: bool = False,
) -> tuple[list[str], dict[str, str], str]:
    char_b64_map = char_b64_map or {}
    char_anchors = char_anchors or {}

    if force_all_character_refs and char_b64_map:
        all_names = list(char_b64_map.keys())
        all_anchors = {name: char_anchors[name] for name in all_names if name in char_anchors}
        return (
            [char_b64_map[name] for name in all_names],
            all_anchors,
            _build_cover_style_character_reference_note(
                all_names,
                all_anchors,
                preserve_full_appearance=preserve_full_appearance,
            ),
        )

    structured_names = _resolve_cast_character_names(scene_cast_names, char_b64_map)
    if structured_names:
        page_b64s = [char_b64_map[name] for name in structured_names if name in char_b64_map]
        page_anchors = {name: char_anchors[name] for name in structured_names if name in char_anchors}
        if use_cover_style_reference_lock:
            return (
                page_b64s,
                page_anchors,
                _build_cover_style_character_reference_note(
                    structured_names,
                    page_anchors,
                    preserve_full_appearance=preserve_full_appearance,
                ),
            )
        return page_b64s, page_anchors, _build_character_reference_note(structured_names, page_anchors)

    resolved_names = _resolve_scene_character_names(scene_prompt, char_b64_map)
    if resolved_names:
        page_b64s = [char_b64_map[name] for name in resolved_names if name in char_b64_map]
        page_anchors = {name: char_anchors[name] for name in resolved_names if name in char_anchors}
        if use_cover_style_reference_lock:
            return (
                page_b64s,
                page_anchors,
                _build_cover_style_character_reference_note(
                    resolved_names,
                    page_anchors,
                    preserve_full_appearance=preserve_full_appearance,
                ),
            )
        return page_b64s, page_anchors, _build_character_reference_note(resolved_names, page_anchors)

    if len(char_b64_map) > 1:
        # Name resolution failed — if we know who the story's subject is, default to their
        # reference only. Sending all references when only one person is shown causes the
        # image model to use the wrong face or blend identities.
        canonical = next(
            (n for n in char_b64_map if _normalize_name(n) == _normalize_name(recipient_name)),
            None,
        ) if recipient_name else None
        if canonical:
            fb_anchors = {canonical: char_anchors[canonical]} if canonical in char_anchors else {}
            char_ref_note = (
                _build_cover_style_character_reference_note(
                    [canonical],
                    fb_anchors,
                    preserve_full_appearance=preserve_full_appearance,
                )
                if use_cover_style_reference_lock
                else _build_character_reference_note([canonical], fb_anchors)
            )
            return (
                [char_b64_map[canonical]],
                fb_anchors,
                char_ref_note,
            )
        fallback_names = list(char_b64_map.keys())
        fallback_anchors = {name: char_anchors[name] for name in fallback_names if name in char_anchors}
        fallback_note = (
            _build_cover_style_character_reference_note(
                fallback_names,
                fallback_anchors,
                preserve_full_appearance=preserve_full_appearance,
            )
            if use_cover_style_reference_lock
            else _build_character_reference_note(fallback_names, fallback_anchors, fallback_all=True)
        )
        return (
            list(char_b64_map.values()),
            fallback_anchors,
            fallback_note,
        )

    return (
        char_b64_list,
        dict(char_anchors),
        (
            "FULL CHARACTER DESIGN REFERENCE: The attached reference portraits are the canonical character designs. "
            "Reproduce the same person exactly. Never drift into a different face or invent another character."
        ),
    )


def _expand_tags(text: str, strip_tag_details: bool = False) -> str:
    """Expand @Name[details] tags into 'Name (details)' for the image prompt."""
    def bracketed_replacement(match: re.Match) -> str:
        name = " ".join(match.group(1).split())
        details = re.sub(r"\s+", " ", match.group(2) or "").strip()
        if strip_tag_details or not details:
            return name
        return f"{name} ({details})"

    expanded = BRACKETED_CHAR_PATTERN.sub(bracketed_replacement, text)
    return BARE_CHAR_PATTERN.sub(lambda match: " ".join(match.group(1).split()), expanded)


def _clean_visible_text(text: str) -> str:
    """Remove image-prompt character tags from text that is painted onto the page."""
    cleaned = BRACKETED_CHAR_PATTERN.sub(
        lambda match: " ".join(match.group(1).split()),
        text or "",
    )
    cleaned = BARE_CHAR_PATTERN.sub(lambda match: " ".join(match.group(1).split()), cleaned)
    cleaned = re.sub(r"\[[^\]]{0,200}\]", "", cleaned)
    cleaned = cleaned.replace("@", "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _build_edit_prompt(
    scene_clean: str,
    title: str,
    body_formatted: str,
    art_style_prompt: str,
    char_anchors: dict[str, str] | None = None,
    char_ref_note: str = "",
    visible_names: list[str] | None = None,
    absent_names: list[str] | None = None,
) -> str:
    """
    Build the full RunPod image generation prompt string.

    Art style is anchored at the very start and repeated at the end as a lock.
    """
    anchor_block = ""
    if char_anchors:
        anchor_lines = "\n".join(f"  - {name}: {desc}" for name, desc in char_anchors.items())
        anchor_block = (
            "CHARACTER PHYSICAL ANCHORS - reproduce these traits exactly in this illustration. "
            "These never change across any page:\n"
            f"{anchor_lines}\n"
            "Do not alter, drift, or invent any of the above physical features.\n\n"
        )

    reference_header = ""
    if char_ref_note:
        reference_header = (
            "READ FIRST - CHARACTER IDENTITY AND REFERENCE IMAGES:\n"
            f"{char_ref_note}\n\n"
        )

    reference_usage_rule = ""
    if char_ref_note or visible_names:
        reference_usage_rule = (
            "REFERENCE IMAGE USAGE - the attached images are invisible identity sources only. "
            "They are NOT scene images, NOT props, NOT photos to paste, and NOT layout elements. "
            "Never draw, paste, trace, frame, collage, thumbnail, inset, picture-in-picture, or reproduce "
            "any uploaded reference image on the canvas. "
            "No portrait photo, ID photo, framed photo, wall photo, poster, painting, reference sheet, "
            "memory photo, reflection, or small source-image box may appear anywhere in the final page. "
            "Use each reference only to copy the exact face, body, apparent age, gender presentation, hair, "
            "skin tone, outfit, and identity onto that character's single full scene figure. "
            "All visible faces must be part of the actual listed scene characters, not separate images or decorations.\n\n"
        )

    cast_lock = ""
    if visible_names:
        cast_lines = "\n".join(
            f"  - {name}: exactly one visible body and face, use Reference image {idx} only"
            for idx, name in enumerate(visible_names, start=1)
        )
        count = len(visible_names)
        cast_lock = (
            "SCENE VISIBLE CAST - this is the only source of truth for humans in the illustration.\n"
            f"Draw EXACTLY {count} human figure(s), no more and no fewer:\n"
            f"{cast_lines}\n"
            "Each listed character appears exactly once. Do not create duplicate portraits, duplicate bodies, "
            "copies, reflections, paintings, framed photos, background versions, or memory echoes of any listed character. "
            "Do not render the uploaded reference portraits themselves as thumbnails, photo frames, posters, or inset images. "
            "Do not reuse one reference face for a second named character. "
            "Every listed character must be a clear foreground or midground person with a readable face copied from their own reference image. "
            "Never render a listed character as tiny, distant, blurred, faded, translucent, partially hidden, cropped, silhouetted, or placed in the background. "
            "If a character is visible, make them large enough and clear enough to identify as the exact person from the uploaded portrait. "
            "The background must contain scenery and objects only: no human-like shapes, faces, heads, hair, bodies, silhouettes, shadows, couples, families, children, women, men, boys, girls, bystanders, passersby, memory figures, reflections, photos, posters, statues, or paintings of people. "
            "Do not infer additional people from the title, story body, pronouns, dialogue, or relationship words. "
            "The title and story body are typography only, never visual casting instructions.\n"
            "BACKGROUND SCENE LOCK: The background must match this scene's location and nothing else. "
            "Never show a different physical location in the background, through a window, as a composite, or as a secondary scene. "
            "If the scene is indoors (restaurant, home, classroom), the background shows only indoor elements — walls, furniture, lighting, decor. "
            "Never show an outdoor cricket ground, sports field, trees with players, or any outdoor scene behind an indoor setting. "
            "If the scene is outdoors (cricket ground, park, street), the background shows only that outdoor environment. "
            "Never blend two locations into one image.\n"
            + (
                "ABSENT CHARACTERS - these people are NOT in this scene and must NOT appear anywhere in the image: "
                + ", ".join(absent_names)
                + ". Do not draw them, even partially, even in the background, even if the story text mentions them.\n"
                if absent_names else ""
            )
            + "\n"
        )

    style_header = (
        f"ART STYLE MANDATE - follow strictly throughout: {art_style_prompt}. "
        f"Every element of this image must conform to this style. "
        f"Do not default to any other style.\n\n"
    )
    base = settings.PROMPT_EDIT_IMAGE_LAYOUT.format(
        scene_clean=scene_clean,
        title=title,
        body_formatted=body_formatted,
        art_style_prompt=art_style_prompt,
        char_ref_note=(
            "VISIBLE TEXT RULE: Do not paint character prompt tags, @ symbols, square brackets, "
            "or visual-descriptor syntax anywhere in the parchment text. Only paint the exact "
            "title and story body supplied in the mandatory text section. "
            "VISUAL CAST RULE: The title and story body are typography only; do not infer, add, "
            "duplicate, or replace human characters from pronouns, dialogue, relationship words, "
            "or narrative text. Use only the character references and the illustrated scene for visible people. "
            "No tiny, faded, background, reflected, silhouetted, or portrait-like human figures may appear. "
        ),
    )
    style_footer = (
        f"\n\nFINAL STYLE LOCK: {art_style_prompt}. "
        f"This art style must be visible in every part of the image. Do not deviate."
    )
    # Placed last so it overrides any absent-character names the model encountered
    # in the body text above (e.g. "Pavan's laughter" on a Shashi+Lohith page).
    absent_footer = ""
    if absent_names and visible_names:
        absent_footer = (
            f"\n\nFINAL CAST LOCK — overrides all story text above: "
            f"The ONLY human figures in this image are {', '.join(visible_names)}. "
            f"The name(s) {', '.join(absent_names)} appear in the story body as painted typography only. "
            f"Do NOT draw {', '.join(absent_names)} anywhere — not in foreground, background, reflection, "
            f"silhouette, or implied form. Treat their names as ink on parchment, not as visual characters."
        )

    # Mirrors the RE-ANCHOR pattern from images/service.py IDENTITY_LOCK_FALLBACK:
    # placed after the body text so the model actively revisits reference portraits
    # right before generating, rather than relying on bindings read much earlier.
    re_anchor = ""
    if visible_names:
        bindings = "; ".join(
            f"{name} → Reference image {idx} ONLY"
            for idx, name in enumerate(visible_names, start=1)
        )
        re_anchor = (
            f"\n\n--- RE-ANCHOR TO REFERENCE — READ AFTER THE SCENE ---\n"
            f"You have read the story body above. Now look back at the reference portrait(s) before generating.\n"
            f"Draw: {bindings}.\n"
            "These assignments are by CHARACTER NAME — they do not change based on "
            "where each character stands in the composition. "
            "Every character must be immediately recognisable as the exact person from their own reference portrait: "
            "same face, same age, same build, same features. "
            "Do NOT drift from the reference portraits based on anything in the story text above.\n"
            "STYLIZED ART RULE: Even when the art style is anime, cartoon, painterly, or any non-photographic style, "
            "each character's identity must remain anchored to their reference portrait. "
            "Translate their real features — skin tone, face shape, hair colour and style, facial structure, "
            "distinctive marks — into the chosen art style. "
            "The result must be a recognisable stylised interpretation of THAT specific person, "
            "not a generic placeholder character with default anime/cartoon features. "
            "A character with dark skin in the reference must have dark skin in the illustration. "
            "A character with curly hair must have curly hair. "
            "Do not homogenise different people into the same generic face."
        )

    return reference_usage_rule + reference_header + cast_lock + anchor_block + style_header + base + style_footer + absent_footer + re_anchor


async def generate_page_image(
    scene_prompt: str,
    char_b64_list: list[str],
    title: str,
    body: str,
    page_num: int,
    total_pages: int,
    art_style_prompt: str = "watercolour and gouache, warm cinematic golden lighting, painterly",
    char_anchors: dict[str, str] | None = None,
    char_b64_map: dict[str, str] | None = None,
    abort_event: asyncio.Event | None = None,
    recipient_name: str = "",
    scene_cast_names: list[str] | str | None = None,
    force_all_character_refs: bool = False,
    use_cover_style_reference_lock: bool = False,
    preserve_full_appearance: bool = False,
) -> Image.Image:
    """
    Generate one storybook page image via RunPod (synchronous polling).
    Returns a PIL Image.
    Raises ValueError on failure.
    """
    headers = {"Authorization": f"Bearer {settings.RUNPOD_API_KEY}", "Content-Type": "application/json"}

    original_scene_prompt = scene_prompt
    structured_cast_names = _resolve_cast_character_names(scene_cast_names, char_b64_map)
    # Always sort by canonical upload order so Reference image N maps to the same
    # character on every page — prevents reference-slot swaps causing wrong faces.
    if structured_cast_names and char_b64_map:
        canonical_order = list(char_b64_map.keys())
        structured_cast_names = sorted(
            structured_cast_names,
            key=lambda n: canonical_order.index(n) if n in canonical_order else len(canonical_order),
        )
    scene_prompt = _sanitize_scene_character_tags(scene_prompt, char_b64_map)
    if structured_cast_names:
        scene_prompt = _sanitize_scene_to_visible_cast(scene_prompt, structured_cast_names, char_b64_map)
    if use_cover_style_reference_lock or preserve_full_appearance:
        scene_prompt = _sanitize_untagged_human_nouns(scene_prompt, char_b64_map)
    if scene_prompt != original_scene_prompt:
        print(f"[RunPod] Page {page_num}/{total_pages} | Sanitized scene character hints")

    page_b64s, page_anchors, char_ref_note = _resolve_page_character_refs(
        scene_prompt=scene_prompt,
        char_b64_list=char_b64_list,
        char_b64_map=char_b64_map,
        char_anchors=char_anchors,
        recipient_name=recipient_name,
        scene_cast_names=structured_cast_names,
        force_all_character_refs=force_all_character_refs,
        use_cover_style_reference_lock=use_cover_style_reference_lock,
        preserve_full_appearance=preserve_full_appearance,
    )

    scene_clean = _expand_tags(
        scene_prompt,
        strip_tag_details=use_cover_style_reference_lock or preserve_full_appearance,
    )
    title_clean = _clean_visible_text(title)
    body_clean = _clean_visible_text(body)
    body_formatted = " / ".join(textwrap.wrap(body_clean, width=32))
    visible_names: list[str] = list(structured_cast_names)
    if force_all_character_refs and char_b64_map:
        visible_names = list(char_b64_map.keys())
    if not visible_names:
        visible_names = _resolve_scene_character_names(scene_prompt, char_b64_map or {})
    if not visible_names and char_b64_map and len(page_b64s) == len(char_b64_map):
        visible_names = list(char_b64_map.keys())
    if not visible_names:
        visible_names = list(page_anchors.keys())
    if not visible_names and len(page_b64s) == 1 and len(char_b64_map or {}) == 1:
        visible_names = list((char_b64_map or {}).keys())
    cast_prefix = _visible_cast_scene_prefix(visible_names)
    if cast_prefix:
        scene_clean = f"{cast_prefix} {scene_clean}".strip()

    visible_set = set(visible_names)
    absent_names = [n for n in (char_b64_map or {}) if n not in visible_set] or None

    edit_prompt = _build_edit_prompt(
        scene_clean=scene_clean,
        title=title_clean,
        body_formatted=body_formatted,
        art_style_prompt=art_style_prompt,
        char_anchors=page_anchors,
        char_ref_note=char_ref_note,
        visible_names=visible_names,
        absent_names=absent_names,
    )

    payload: dict = {
        "input": {
            "prompt": edit_prompt,
            "aspect_ratio": "16:9",
            "width": 1344,
            "height": 768,
            "enable_safety_checker": False,
        }
    }
    if page_b64s:
        payload["input"]["images"] = page_b64s

    visible_cast = ", ".join(visible_names) if visible_names else "unresolved"
    print(
        f"[RunPod] Page {page_num}/{total_pages} | Visible cast: {visible_cast} "
        f"| Refs: {len(page_b64s)} | Prompt chars: {len(edit_prompt)}"
    )
    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(settings.RUNPOD_URL, headers=headers, json=payload)
    print(f"[RunPod] HTTP {resp.status_code}")
    if resp.is_error:
        print(f"[RunPod] Error: {resp.text[:500]}")
    resp.raise_for_status()

    data = orjson.loads(resp.content)
    job_id = data.get("id")
    status = data.get("status", "")
    print(f"[RunPod] Status: {status} | Job: {job_id}")

    if status not in ("COMPLETED", "FAILED") and job_id:
        status_url = f"{settings.RUNPOD_BASE}/status/{job_id}"
        async with httpx.AsyncClient(timeout=30) as poll_client:
            for attempt in range(100):
                wait = min(2 * (1.5 ** attempt), 8)
                await asyncio.sleep(wait)
                if abort_event and abort_event.is_set():
                    raise SafetyViolationError("Generation aborted - safety flag on another page.")
                sr = await poll_client.get(status_url, headers=headers)
                sr.raise_for_status()
                data = orjson.loads(sr.content)
                status = data.get("status", "")
                print(f"[RunPod] Poll {attempt+1}: {status}")
                if status in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
                    break

    if status in ("FAILED", "CANCELLED", "TIMED_OUT"):
        err_str = str(data.get("error", data)).lower()
        if any(word in err_str for word in ["nsfw", "safety", "flagged", "moderation"]):
            raise SafetyViolationError("Image AI safety filter triggered on page.")
        raise ValueError(f"RunPod job failed: {data.get('error', data)}")
    if status != "COMPLETED":
        raise ValueError(f"RunPod timed out. Last status: {status}")

    output = data.get("output")
    print(f"[RunPod] Output preview: {str(output)[:120]}")

    def pick_first(value):
        return value[0] if isinstance(value, list) and value else value

    payload_img = None
    if isinstance(output, list):
        payload_img = pick_first(output)
    elif isinstance(output, dict):
        payload_img = (
            pick_first(output.get("images"))
            or pick_first(output.get("image"))
            or pick_first(output.get("result"))
        )
    elif isinstance(output, str):
        payload_img = output

    if not payload_img:
        raise ValueError(f"No image in RunPod output: {str(output)[:300]}")

    if isinstance(payload_img, str) and payload_img.startswith(("http://", "https://")):
        async with httpx.AsyncClient(timeout=60) as dl_client:
            ir = await dl_client.get(payload_img)
        ir.raise_for_status()
        img = Image.open(io.BytesIO(ir.content)).convert("RGB")
        print(f"[RunPod] Downloaded from URL: {img.size}")
        return img

    if not isinstance(payload_img, str):
        raise ValueError(f"Unsupported payload type: {type(payload_img)}")

    if payload_img.startswith("data:image") and "," in payload_img:
        payload_img = payload_img.split(",", 1)[1]

    img = Image.open(io.BytesIO(base64.b64decode(payload_img))).convert("RGB")
    print(f"[RunPod] Decoded base64: {img.size}")
    return img


def compose_page(img: Image.Image, page_num: int = 1) -> Image.Image:
    """
    Resize the generated page to 4800×2400 (16×8 in @ 300 DPI).
    RunPod generates 16:9; stretching to 2:1 adds ~14% horizontal width — acceptable for print.
    """
    img_rgb = img.convert("RGB")
    src_w, src_h = img_rgb.size
    if src_h > src_w * 1.2:
        img_rgb = img_rgb.rotate(90, expand=True)
        src_w, src_h = img_rgb.size

    # Stretch to print dimensions (16:9 → 2:1, ~14% horizontal stretch)
    canvas = img_rgb.resize((TARGET_W, TARGET_H), Image.LANCZOS)
    print(f"[Compose] Page {page_num} | {src_w}x{src_h} → {TARGET_W}x{TARGET_H}@{TARGET_DPI}dpi | gutter=none")
    return canvas


def make_placeholder(pnum: int, reason: str = "") -> Image.Image:
    """Create a placeholder matching the final print dimensions."""
    img = Image.new("RGB", (TARGET_W, TARGET_H), (220, 210, 195))
    if reason:
        print(f"[Page {pnum}] Placeholder. Reason: {reason}")
    return img
