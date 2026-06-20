"""
Character details parsing utilities.
Self-contained — no imports from other app modules.
"""
import re
import logging
from typing import Dict

logger = logging.getLogger("story_api")


def normalize_character_details(character_details: str | None) -> str:
    if not character_details:
        return ""
    text = character_details.strip()
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\\n", "\n")
    text = re.sub(r"\s*/n\s*", "\n", text)
    return text


def parse_character_map(character_details: str) -> Dict[str, str]:
    """Parse 'Name: description\\nName2: description2' into a dict."""
    character_map = {}
    normalized = normalize_character_details(character_details)

    for line in (normalized or "").splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        name, desc = line.split(":", 1)
        name, desc = name.strip(), desc.strip()
        if name and desc:
            character_map[name] = desc

    # Fallback: multiple characters on one line ("Name1: ... Name2: ...")
    span_pattern = re.compile(
        r"(?<!\w)([A-Z][A-Za-z0-9_'-]*(?:\s+[A-Z][A-Za-z0-9_'-]*){0,2})\s*:"
    )
    matches = list(span_pattern.finditer(normalized))
    if len(matches) > 1:
        span_map: Dict[str, str] = {}
        for idx, match in enumerate(matches):
            name = match.group(1).strip()
            start = match.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(normalized)
            desc = normalized[start:end].strip(" \n\t,;")
            if name and desc:
                span_map[name] = desc
        if len(span_map) > len(character_map):
            return span_map

    return character_map
