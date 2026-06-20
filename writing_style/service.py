"""
Writing Style Management Service
"""
import os
import time
import logging
import asyncio
from datetime import datetime
from typing import Dict, List
from core.config import settings
from core.llm import call_llm
from core.db import (
    render_prompt, PromptKeys,
    styles_collection, get_functions, render_functions, FunctionKeys
)
from utils.text_utils import extract_json_from_text
from utils.genre_utils import normalize_genre, parse_genres

logger = logging.getLogger("storybook_api")

CLASSIFY_BOOK_TYPE_FALLBACK = """Classify this book into ONE category:
- narrative_story
- coloring_or_activity_book
- poetry_or_rhymes
- instructional

TEXT:
{{ text }}"""

STYLE_ANALYSIS_FALLBACK = """Analyze the writing style of the following story.

Return JSON ONLY with:
{
  "writing_style": "...",
  "example": "..."
}

STORY:
{{ story_text }}"""

# Session management
SESSION_UPLOADS = {}

async def cleanup_expired_sessions():
    """Remove expired upload sessions asynchronously."""
    now = time.time()
    expired = [
        uid for uid, data in SESSION_UPLOADS.items()
        if now - data["created_at"] > settings.SESSION_TTL_SECONDS
    ]

    for uid in expired:
        for p in SESSION_UPLOADS[uid]["files"]:
            try:
                await asyncio.to_thread(os.unlink, p)
            except:
                pass
        del SESSION_UPLOADS[uid]
        logger.warning(f"[TTL] Cleared expired upload session user_id={uid}")

async def ttl_worker():
    """Background task to cleanup expired sessions"""
    while True:
        try:
            await cleanup_expired_sessions()
        except Exception as e:
            logger.error(f"[TTL_WORKER] error={e}")
        await asyncio.sleep(300)  # every 5 minutes

async def classify_book_type(text: str) -> str:
    """Classify book into one category asynchronously."""
    logger.info("Classifying book type")
    try:
        prompt = await render_prompt(
            PromptKeys.BOOK_CLASSIFIER,
            fallback_content=CLASSIFY_BOOK_TYPE_FALLBACK,
            text=text[:2000]
        )

        response = await call_llm(
            model=settings.STORY_MODEL,
            messages=[
                {"role": "system", "content": "You are a book classification engine."},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            max_tokens=10,
            purpose="classify_book_type",
        )

        book_type = response.choices[0].message.content.strip().lower()
        logger.info(f"Classified as {book_type}")
        return book_type
    except Exception as e:
        logger.exception("classify_book_type failed: %s", e)
        raise

def build_prompt(books_text: Dict[str, str]) -> str:
    """Build metadata extraction prompt (CPU bound, fine as sync)."""
    # This is a specialized build function used for batch processing
    prompt = "Extract metadata from each book. Return JSON ONLY.\n\n"
    for book_id, text in books_text.items():
        prompt += f"{book_id}:\n\"\"\"{text}\"\"\"\n\n"

    prompt += (
        "{\n"
        "  \"book_id\": {\n"
        "    \"title\": \"\",\n"
        "    \"writing_style\": \"\",\n"
        "    \"genre\": \"\",\n"
        "    \"example\": \"\"\n"
        "  }\n"
        "}"
    )
    return prompt


async def genre_writing_style(genre: str) -> str:

    """Get writing style description for genre asynchronously."""
    try:
        writing_styles = await render_functions(FunctionKeys.GENERE_WRITING_STYLE)
        return writing_styles.get(genre, "")
    except Exception as e:
        logger.exception("genre_writing_style failed: %s", e)
        raise

async def genre_visual_style(genre: str):
    """Get visual style description for genre asynchronously."""
    try:
        genre_styles = await render_functions(FunctionKeys.GENERE_VISUAL_STYLE)
        return genre_styles.get(genre, "")
    except Exception as e:
        logger.exception("genre_visual_style failed: %s", e)
        raise

def fallback_writing_style(genre: str) -> str:
    """Fallback writing style if no match found."""
    return (
        f"Gentle, imaginative storytelling suited for {genre}. "
        "Simple language, clear emotional beats, and vivid but accessible imagery. "
        "Warm pacing designed for young readers."
    )

async def load_genre_style_map(user_id: str) -> dict:
    """Load user's genre-style mapping asynchronously."""
    try:
        doc = await styles_collection.find_one({"user_id": user_id})
        if not doc:
            return {}

        genre_map = {}
        for book in doc.get("books", []):
            genre = normalize_genre(book.get("genre", ""))
            example = book.get("example", "").strip()
            style = book.get("writing_style", "").strip()

            if not genre or not example:
                continue

            if genre not in genre_map or len(example) > len(genre_map[genre]["example"]):
                genre_map[genre] = {
                    "writing_style": style,
                    "example": example
                }

        return genre_map
    except Exception as e:
        logger.exception("load_genre_style_map failed: %s", e)
        raise

ALLOWED_BOOK_TYPES_FOR_STATIC_STYLE = {
    "narrative_story",
    "memoir",
    "poetry",
    "keepsake book",
    "fiction",
    "travel narrative",
}

async def map_to_core_genre(raw_genre: str) -> str:
    """Map raw genre to core genre via DB configuration."""
    g = (raw_genre or "").lower()
    
    mapping = await render_functions(FunctionKeys.GENERE_MAPPING)
    if isinstance(mapping, dict):
        for core_genre, keywords in mapping.items():
            if any(x in g for x in keywords):
                return core_genre

    # Fallback
    if any(x in g for x in ["memoir", "keepsake", "family", "personal", "poetry"]):
        return "family"
    if any(x in g for x in ["fantasy", "magic"]):
        return "fantasy"
    if any(x in g for x in ["travel", "journey", "adventure"]):
        return "adventure"
    if "fiction" in g:
        return "fiction"
    return "unknown"

async def build_static_genre_style_map(books: list[dict]) -> dict:
    """Build static genre style map from books asynchronously."""
    genre_map: dict[str, dict] = {}

    for book in books:
        book_type = (book.get("book_type") or "").lower()
        if book_type not in ALLOWED_BOOK_TYPES_FOR_STATIC_STYLE:
            continue

        core_genre = await map_to_core_genre(book.get("genre", ""))
        if core_genre == "unknown":
            continue

        entry = genre_map.setdefault(
            core_genre,
            {"styles": [], "examples": []}
        )

        style = (book.get("writing_style") or "").strip()
        example = (book.get("example") or "").strip()

        if style:
            entry["styles"].append(style)
        if example:
            entry["examples"].append(example)

    final = {}
    for genre, data in genre_map.items():
        if not data["examples"]:
            continue

        final[genre] = {
            "writing_style": " ".join(set(data["styles"])),
            "example": max(data["examples"], key=len),
        }

    return final

async def load_static_genre_style_map(user_id: str) -> dict:
    """Load static genre style map for user asynchronously."""
    try:
        doc = await styles_collection.find_one({"user_id": user_id})
        if not doc:
            return {}

        return await build_static_genre_style_map(doc.get("books", []))
    except Exception as e:
        logger.exception("load_static_genre_style_map failed: %s", e)
        raise

async def save_writing_style(
    *,
    user_id: str,
    genre: str,
    story_text: str
):
    """Save writing style from generated story asynchronously."""
    if not user_id or not story_text:
        return

    try:
        prompt = (
            "Analyze the writing style of the following story.\n\n"
            "Return JSON ONLY with:\n"
            "{\n"
            '  "writing_style": "...",\n'
            '  "example": "..."\n'
            "}\n\n"
            "STORY:\n"
            f"{story_text[:6000]}"
        )

        resp = await call_llm(
            model=settings.STORY_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            purpose="save_writing_style",
        )

        parsed = extract_json_from_text(
            resp.choices[0].message.content.strip()
        )

        if not parsed:
            return

        norm_genre = normalize_genre(genre)
        await styles_collection.update_one(
            {"user_id": user_id},
            {
                "$set": {
                    "generated_at": datetime.utcnow()
                },
                "$push": {
                    "books": {
                        "genre": norm_genre,
                        "writing_style": parsed.get("writing_style", ""),
                        "example": parsed.get("example", ""),
                        "source": "generated_story"
                    }
                }
            },
            upsert=True
        )

        logger.info(f"[STYLE_SAVED] user={user_id} genre={genre}")

    except Exception as e:
        logger.warning(f"[STYLE_SAVE_FAIL] {e}")
