"""
Writing Style API Routes
"""
import os
import re
import json
import uuid
import hashlib
import tempfile
import logging
import asyncio
from pathlib import Path
from typing import List
from fastapi import APIRouter, UploadFile, File, Query, HTTPException, Form
from core.llm import call_llm
from core.config import settings
from core.db import styles_collection, get_prompt, PromptKeys, render_functions, FunctionKeys
from utils.text_utils import (
    extract_text_from_pdf,
    extract_text_from_docx,
    extract_text_from_txt
)
from utils.genre_utils import normalize_genre
from .service import (
    SESSION_UPLOADS,
    load_genre_style_map
)

logger = logging.getLogger("storybook_api")
router = APIRouter()



@router.post(
    "/upload-books",
    openapi_extra={
        "requestBody": {
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "user_id": {"type": "string"},
                            "files": {
                                "type": "array",
                                "items": {"type": "string", "format": "binary"},
                            },
                        },
                        "required": ["user_id", "files"],
                    }
                }
            }
        }
    },
)
async def upload_books(
    user_id: str = Form(...),
    files: List[UploadFile] = File(...)
):
    """Upload book files for processing"""
    logger.info(
        "Writing style upload-books called | user_id=%s | files=%s",
        user_id,
        len(files)
    )
    if user_id not in SESSION_UPLOADS:
        SESSION_UPLOADS[user_id] = {
            "files": [],
            "created_at": __import__("time").time()
        }

    for file in files:
        ext = Path(file.filename).suffix.lower()
        if ext not in {".pdf", ".docx", ".txt"}:
            continue

        try:
            contents = await file.read()
            def _write_temp():
                tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
                tmp.write(contents)
                tmp.close()
                return tmp.name
            tmp_name = await asyncio.to_thread(_write_temp)
            SESSION_UPLOADS[user_id]["files"].append(tmp_name)
        except Exception:
            logger.exception("Failed to write temp file for upload | user_id=%s | file=%s", user_id, file.filename)
            raise HTTPException(status_code=500, detail=f"Failed to process uploaded file: {file.filename}")

    if not SESSION_UPLOADS[user_id]["files"]:
        logger.warning("Writing style upload-books failed | user_id=%s | reason=no_valid_files", user_id)
        raise HTTPException(400, "No valid files uploaded")

    return {
        "status": "uploaded",
        "files_uploaded": len(SESSION_UPLOADS[user_id]["files"]),
        "next_step": "Call /process-books"
    }

@router.post("/process-books")
async def process_books(user_id: str):
    """Process uploaded books and extract writing style"""
    logger.info("Writing style process-books called | user_id=%s", user_id)
    if user_id not in SESSION_UPLOADS:
        logger.warning("Writing style process-books failed | user_id=%s | reason=no_uploads", user_id)
        raise HTTPException(400, "No uploaded files found for this user")

    books_text = {}
    
    # Process files in parallel threads
    async def process_one_file(path):
        ext = Path(path).suffix.lower()
        def _extract():
            if ext == ".pdf": return extract_text_from_pdf(Path(path))
            elif ext == ".docx": return extract_text_from_docx(Path(path))
            else: return extract_text_from_txt(Path(path))
        
        text = await asyncio.to_thread(_extract)
        content_hash = hashlib.sha256((Path(path).name + text[:5000]).encode("utf-8")).hexdigest()
        return text[:12000], content_hash

    tasks = [process_one_file(p) for p in SESSION_UPLOADS[user_id]["files"]]
    extracted_data = await asyncio.gather(*tasks)

    books_meta = []
    prompt = "Extract metadata from each book. Return JSON ONLY.\n\n"
    
    for i, (text, chash) in enumerate(extracted_data):
        book_id = f"book_{uuid.uuid4().hex[:8]}"
        books_text[book_id] = (text, chash)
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

    # Extract metadata using LLM
    try:
        system_prompt = await get_prompt(PromptKeys.WRITING_STYLE_EXTRACTION)
        completion = await call_llm(
            model=settings.STORY_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
            purpose="extract_writing_style_metadata",
        )
    except Exception:
        logger.exception("Writing style LLM extraction failed | user_id=%s", user_id)
        raise HTTPException(status_code=503, detail="Writing style extraction failed. Please try again.")

    match = re.search(r"\{.*\}", completion.choices[0].message.content, re.DOTALL)
    if not match:
        logger.error("Writing style LLM returned no JSON | user_id=%s", user_id)
        raise HTTPException(500, "Style extraction returned no usable data.")

    try:
        parsed = json.loads(match.group())
    except json.JSONDecodeError:
        logger.error("Writing style LLM returned invalid JSON | user_id=%s", user_id)
        raise HTTPException(500, "Style extraction returned malformed data.")

    for book_id, data in parsed.items():
        if book_id in books_text:
            chash = books_text[book_id][1]
            books_meta.append({
                "book_id": book_id,
                "title": data.get("title", ""),
                "genre": normalize_genre(data.get("genre", "")),
                "writing_style": data.get("writing_style", ""),
                "example": data.get("example", ""),
                "hash": chash
            })

    # Check for duplicates in MongoDB
    existing = await styles_collection.find_one({"user_id": user_id}, {"books.hash": 1}) or {}
    existing_hashes = {b["hash"] for b in existing.get("books", []) if "hash" in b}

    books_meta = [b for b in books_meta if b.get("hash") not in existing_hashes]

    # Save to MongoDB
    if books_meta:
        try:
            await styles_collection.update_one(
                {"user_id": user_id},
                {
                    "$set": {"generated_at": __import__("datetime").datetime.utcnow()},
                    "$push": {"books": {"$each": books_meta}}
                },
                upsert=True
            )
        except Exception:
            logger.exception("MongoDB save failed for writing style | user_id=%s", user_id)
            raise HTTPException(status_code=503, detail="Failed to save writing style. Please try again.")

    # Clean temp files
    try:
        for p in SESSION_UPLOADS[user_id]["files"]:
            await asyncio.to_thread(os.unlink, p)
    except Exception:
        logger.warning("Temp file cleanup failed | user_id=%s", user_id)
    finally:
        SESSION_UPLOADS.pop(user_id, None)

    return {"status": "success", "books_processed": len(books_meta)}

@router.get("/genres")
async def get_genres(user_id: str):
    """Get available genres for user"""
    genre_map = await load_genre_style_map(user_id)
    return {"genres": sorted(genre_map.keys())}

@router.get("/art-styles")
async def list_art_styles():
    """List supported visual art styles from database"""
    try:
        styles = await render_functions(FunctionKeys.ART_VISUAL_STYLES)
        if isinstance(styles, dict):
            return {"art_styles": sorted(styles.keys())}
        return {"art_styles": []}
    except Exception as e:
        logger.error(f"Failed to load art styles from DB: {e}")
        return {"art_styles": []}

@router.get("/tones")
async def list_tones():
    """List supported story tones"""
    tones = [
        "Loved", "Safe", "Joyful", "Playful", "Curious",
        "Brave", "Motivated", "Proud", "Remembered", "Understood",
    ]
    return {"tones": tones}
