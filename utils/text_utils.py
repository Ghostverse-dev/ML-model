"""
Text processing utilities.
Self-contained — no imports from other app modules.
"""
import re
import json
import logging
import pdfplumber
from pathlib import Path
from docx import Document
from typing import Optional, Dict

logger = logging.getLogger("story_api")

# ── Text file extraction ──────────────────────────────────────────────────────

def extract_text_from_pdf(path: Path) -> str:
    """Extract text from PDF file"""
    text = ""
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                text += page_text + "\n"
    return text

def extract_text_from_docx(path: Path) -> str:
    """Extract text from DOCX file"""
    doc = Document(path)
    return "\n".join(p.text for p in doc.paragraphs if p.text.strip())

def extract_text_from_txt(path: Path) -> str:
    """Extract text from TXT file"""
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()

# ── JSON extraction ───────────────────────────────────────────────────────────

def repair_json_commas(text: str) -> str:
    """Attempt to fix common LLM JSON errors like missing commas between properties."""
    # Handle missing commas between property keys on new lines
    # e.g. "key": "value" \n "next_key"
    text = re.sub(r'(")\s*\n\s*(")', r'\1,\n\2', text)
    # Handle numbers/booleans/null/objects followed by a new key
    text = re.sub(r'([0-9]|true|false|null|]|})\s*\n\s*(")', r'\1,\n\2', text)
    return text

def extract_json_from_text(text: str) -> Optional[Dict]:
    """Extract first balanced JSON object from a text blob with repair logic."""
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass

    # If direct load fails, try to find a balanced { } block first
    brace_stack = []
    start_idx = None
    for i, ch in enumerate(text):
        if ch == "{":
            if start_idx is None:
                start_idx = i
            brace_stack.append(i)
        elif ch == "}":
            if brace_stack:
                brace_stack.pop()
                if not brace_stack and start_idx is not None:
                    candidate = text[start_idx : i + 1]
                    try:
                        return json.loads(candidate)
                    except Exception:
                        # If balanced block fails, try to repair it
                        try:
                            repaired = repair_json_commas(candidate)
                            return json.loads(repaired)
                        except Exception:
                            start_idx = None
    return None


# ── Page extraction ───────────────────────────────────────────────────────────

def extract_page_from_story(story: str, page_tag: str) -> Optional[str]:
    """Extract text for 'Page N' from free-form story output."""
    story = story.replace("\r\n", "\n")
    number = int(re.findall(r"\d+", page_tag)[0])

    pattern = (
        rf"(?i)"
        rf"(?:^|\n)(?:\*\*|--|\\(|\s*)?"
        rf"\s*{re.escape(page_tag)}\s*"
        rf"(?:\*\*|--|\\)|:)?\s*\n+"
        rf"(.*?)"
        rf"(?=\n(?:\*\*|--|\\(|\s*)?Page\s+{number + 1}\\b"
        rf"(?:\*\*|--|\\)|:)?\s*\n+|$)"
    )
    match = re.search(pattern, story, re.DOTALL)
    if match:
        text = match.group(1).strip()
        text = re.split(r"(?i)\bPage\s+\d+\b", text)[0].strip()
        return text
    return None


# ── Line limit ────────────────────────────────────────────────────────────────

def enforce_page_line_limit(text: str, max_lines: int) -> str:
    if not text:
        return ""
    lines = text.split("\n")
    trimmed = []
    for line in lines:
        trimmed.append(line)
        if len(trimmed) >= max_lines:
            break
    return "\n".join(trimmed)

# ── Character anchors ─────────────────────────────────────────────────────────

def ensure_character_mentions(text: str, names: list[str], max_lines: int = 10) -> str:
    """Inject missing character names into the page text if not present."""
    if not text:
        return text

    # Clean text to base content only
    content = enforce_page_line_limit(text, max_lines)
    
    # Check for each name
    missing = []
    for name in names:
        # Simple case-insensitive check
        if name.lower() not in content.lower():
            missing.append(name)

    if not missing:
        return content

    # Add missing names in a 'stage direction' style at the end of the text
    # This is a fallback to ensure the image generation anchor has context
    stage_dir = f"\nPresent: {', '.join(['@' + n for n in missing])}."
    return content + stage_dir

def remove_stage_directions(text: str) -> str:
    """Removes the fallback 'Present:' stage directions from the text."""
    if not text:
        return text
    return re.sub(r'\nPresent: @.*$', '', text, flags=re.MULTILINE).strip()

def clean_unregistered_anchors(text: str, allowed_names: list[str]) -> str:
    """Remove any @Name or @Name[...] tags that are not in the allowed list,
    and fix partial name matches to use the full official name."""
    if not text:
        return text
    
    placeholders = []
    
    def norm(n): return n.lower().replace("_", " ").strip()

    def find_best_match(found_name: str) -> str | None:
        found_norm = norm(found_name)
        # 1. Exact match
        for allowed in allowed_names:
            if norm(allowed) == found_norm:
                return allowed
                
        # 2. Word intersection (e.g. "@Kid" matches "Little Kid", "@Jane" matches "Jane Doe")
        found_words = set(found_norm.split())
        for allowed in allowed_names:
            allowed_words = set(norm(allowed).split())
            if found_words.intersection(allowed_words):
                return allowed
                
        # 3. Fallback substring match for merged words like "@littlekid" matching "Little Kid"
        for allowed in allowed_names:
            if found_norm and found_norm in norm(allowed).replace(" ", ""):
                return allowed
        for allowed in allowed_names:
            if norm(allowed).replace(" ", "") and norm(allowed).replace(" ", "") in found_norm.replace(" ", ""):
                return allowed
                
        return None

    # 1. First, handle bracketed anchors: @Name[desc]
    bracketed_pattern = r'@([\w\s]+?)\[([^\]]*?)\]'
    def bracketed_replacement(match):
        found_name = match.group(1).strip()
        description = match.group(2)
        matched_allowed = find_best_match(found_name)
        if matched_allowed:
            res = f"@{matched_allowed}[{description}]"
        else:
            res = found_name
        placeholders.append(res)
        return f"__ANCHOR_PH_{len(placeholders)-1}__"

    text = re.sub(bracketed_pattern, bracketed_replacement, text)

    # 2a. Handle bare exact match
    sorted_names = sorted(allowed_names, key=len, reverse=True)
    for name in sorted_names:
        pattern = rf'@({re.escape(name)})(?=[.,!?;:\[\s]|$)'
        def bare_match(match):
            placeholders.append(f"@{name}[]")
            return f"__ANCHOR_PH_{len(placeholders)-1}__"
        text = re.sub(pattern, bare_match, text, flags=re.IGNORECASE)

    # 2b. Handle bare single word partial match
    bare_pattern = r'@([\w_-]+)(?=[.,!?;:\[\s]|$)'
    def bare_replacement(match):
        found_name = match.group(1).strip()
        matched_allowed = find_best_match(found_name)
        if matched_allowed:
            res = f"@{matched_allowed}[]"
        else:
            res = found_name
        placeholders.append(res)
        return f"__ANCHOR_PH_{len(placeholders)-1}__"
    
    text = re.sub(bare_pattern, bare_replacement, text, flags=re.IGNORECASE)

    # 3. Clean up any remaining @ symbols from completely unrecognized things
    text = re.sub(r'@(\w+)', r'\1', text)

    # 4. Restore placeholders
    for i, ph in enumerate(placeholders):
        text = text.replace(f"__ANCHOR_PH_{i}__", ph)

    return text
