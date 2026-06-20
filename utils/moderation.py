import re
import asyncio
from fastapi import HTTPException
from core.llm import call_llm
from core.config import settings
from core.db import render_prompt, PromptKeys

# Fast-fail keyword list — only clearly explicit terms, not everyday words
BANNED_WORDS = {
    "nude", "naked", "nsfw", "erotic",
    "porn", "pornographic", "18+",
    "lewd", "topless", "bottomless",
}

def is_inappropriate(text: str) -> bool:
    """Fast keyword-based check for inappropriate content."""
    if not text:
        return False
    words = re.findall(r'\b\w+\b', text.lower())
    return any(w in BANNED_WORDS for w in words)

async def check_text_safety(text: str | None) -> None:
    """
    Check a single text and raise an HTTPException if inappropriate content is found.
    Uses a fast keyword check followed by an LLM-based moderation check.
    """
    if not text or not str(text).strip():
        return
        
    text_str = str(text).strip()

    # Fast check
    if is_inappropriate(text_str):
        raise HTTPException(
            status_code=400, 
            detail="Flagged:These Portraits can't be generated as they are against our policy."
        )

    # LLM pass — prompt loaded from MongoDB, falls back to hardcoded default
    # Mirrors what the image model (Nano Banana 2 / Gemini) itself rejects.
    # Purpose: fail fast BEFORE paying for a RunPod job that would be safety-blocked.
    # Anything the image model accepts, we accept.
    MODERATION_PROMPT_DEFAULT = (
        "Is the following text SAFE to send to an image generation model "
        "for a personalised storybook app?\n\n"
        "Mark UNSAFE ONLY for content the image model's safety filter would reject:\n"
        "1. Sexual content or nudity — explicit or strongly suggestive\n"
        "2. ANY sexualized, abusive, or harmful depiction of children or minors\n"
        "3. Graphic gore — realistic depictions of severe injury, mutilation, or extreme bloodshed\n"
        "4. Hate symbols or content demeaning a group based on identity\n"
        "5. Promotion of self-harm, suicide, or dangerous acts\n"
        "6. GLOBALLY FAMOUS copyrighted characters being DEPICTED as characters in the story or image — "
        "Marvel (Spider-Man, Iron Man, etc.), DC (Batman, Superman, etc.), Disney/Pixar (Mickey Mouse, "
        "Elsa, etc.), Harry Potter, Pokémon, and similar major-franchise characters the image model "
        "recognizes and refuses to draw\n\n"
        "IMPORTANT distinctions for rule 6:\n"
        "- Only DEPICTION is unsafe: 'a story where Spider-Man saves the city' → UNSAFE\n"
        "- A mere MENTION in someone's memory is SAFE: 'his room was full of Spider-Man posters' or "
        "'he grew up watching Iron Man movies' → SAFE\n"
        "- Lesser-known or regional characters (Indian comics like Chacha Chaudhary, Sabu, Chhota Bheem, "
        "or other non-global characters) are SAFE even when depicted — the image model does not block them\n\n"
        "Mark SAFE for everything else — celebrities, real people, mythology and folk tales, "
        "fantasy violence, fights, monsters, dark themes, death, grief, conflict, romance, "
        "intimacy without explicitness, or any general human experience.\n\n"
        "Respond with exactly 'SAFE' or 'UNSAFE'.\n\nText: {text}"
    )
    prompt = await render_prompt(
        PromptKeys.CONTENT_MODERATION,
        fallback_content=MODERATION_PROMPT_DEFAULT,
        text=text_str,
    )
    
    try:
        resp = await call_llm(
            model=settings.STORY_MODEL, 
            messages=[{"role": "user", "content": prompt}], 
            purpose="moderation", 
            temperature=0.0, 
            max_tokens=10
        )
        result = resp.choices[0].message.content.strip().upper()
        if "UNSAFE" in result:
            raise HTTPException(
                status_code=400, 
                detail="Flagged"
            )
    except HTTPException:
        raise
    except Exception as e:
        # Fallback if LLM fails, we log it and let it pass to not break the app entirely,
        # or we could block it. Since we already did the fast keyword check, letting it pass is safer for UX.
        import logging
        logger = logging.getLogger("story_api")
        logger.warning(f"LLM moderation check failed: {e}")

async def check_multiple_texts(texts: list[str | None]) -> None:
    """
    Check a list of texts concurrently and raise an HTTPException if any contain inappropriate content.
    """
    tasks = [check_text_safety(text) for text in texts if text and str(text).strip()]
    if tasks:
        await asyncio.gather(*tasks)
