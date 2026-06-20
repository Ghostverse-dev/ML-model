"""
Title and Tagline Generation Service
"""
import logging
from typing import List
from core.llm import call_llm
from core.db import render_prompt, PromptKeys

_TITLE_GENERATOR_SYSTEM_FALLBACK = (
    "You are a bestselling book-title creator. Your job is to produce ONLY the final titles — "
    "nothing else. No reasoning, no labels, no numbering, no commentary. Just the titles, one per line."
)
from core.config import settings

logger = logging.getLogger("storybook_api")

async def generate_titles_internal(
    full_story: str,
    genre: str,
    avoid_list: List[str] = None
) -> List[str]:
    """
    Generate 5 simple cinematic titles.
    If avoid_list provided, titles must be different.
    """
    try:
        avoid_list_text = ""
        if avoid_list:
            avoid_list_text = (
                "\n\nAVOID all these previous titles (do NOT repeat or use similar wording):\n"
                + "\n".join(f"- {t}" for t in avoid_list)
            )

        prompt = await render_prompt(
            PromptKeys.TITLE_GENERATOR,
            genre=genre,
            full_story=full_story,
            avoid_list_text=avoid_list_text
        )

        system_prompt = await render_prompt(
            PromptKeys.TITLE_GENERATOR_SYSTEM,
            fallback_content=_TITLE_GENERATOR_SYSTEM_FALLBACK
        )

        resp = await call_llm(
            model=settings.STORY_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            temperature=0.95,
            top_p=0.85,
            frequency_penalty=1.4,
            presence_penalty=1.0,
            purpose="generate_titles",
        )

        raw = resp.choices[0].message.content.strip()

        # Parse titles robustly: strip numbering, bullets, markdown, blank lines
        lines = [t.strip() for t in raw.split("\n") if t.strip()]
        titles = []
        for line in lines:
            # Strip leading numbers, dashes, bullets, bold markers
            cleaned = line.lstrip("1234567890.-*# ").strip("*_ ")
            # Skip lines that look like extraction reasoning (long sentences with punctuation)
            if cleaned and len(cleaned.split()) <= 8 and not cleaned.endswith(":"):
                titles.append(cleaned)

        return titles[:5]
    except Exception as e:
        logger.exception("generate_titles_internal failed: %s", e)
        raise RuntimeError(f"Title generation failed: {e}")

async def generate_tagline_internal(story: str, genre: str) -> str:
    """Generate ONE short cinematic tagline"""
    try:
        prompt = await render_prompt(
            PromptKeys.TAGLINE_GENERATOR,
            genre=genre,
            story=story
        )

        resp = await call_llm(
            model=settings.STORY_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.9,
            purpose="generate_tagline",
        )

        return resp.choices[0].message.content.strip()
    except Exception as e:
        logger.exception("generate_tagline_internal failed: %s", e)
        raise RuntimeError(f"Tagline generation failed: {e}")
