"""
Utility for standardizing image dimensions and aspect ratios across services.
"""
from typing import Tuple

# Standardized Mappings
# - Landscape: 16:9 (Cinematic Widescreen)
# - Portrait: 9:16 (Mobile/Social)
# - Square: 1:1 (Square)

ORIENTATION_MAP = {
    "landscape": {
        "aspect_ratio": "16:9",
        "width": 1024,
        "height": 576,
    },
    "portrait": {
        "aspect_ratio": "9:16",
        "width": 576,
        "height": 1024,
    },
    "square": {
        "aspect_ratio": "1:1",
        "width": 1024,
        "height": 1024,
    }
}

def get_aspect_ratio(orientation: str) -> str:
    """Get standardized aspect ratio string for a given orientation."""
    o = (orientation or "landscape").lower().strip()
    return ORIENTATION_MAP.get(o, ORIENTATION_MAP["landscape"])["aspect_ratio"]

def get_dimensions(orientation: str) -> Tuple[int, int]:
    """Get standardized pixel dimensions (width, height) for a given orientation."""
    o = (orientation or "landscape").lower().strip()
    data = ORIENTATION_MAP.get(o, ORIENTATION_MAP["landscape"])
    return data["width"], data["height"]

def resolve_aspect_ratio(aspect_ratio_or_orientation: str) -> str:
    """
    Resolves a string that could be an orientation (e.g. 'Landscape') 
    or a raw aspect ratio (e.g. '16:9') into a standardized aspect ratio.
    """
    val = (aspect_ratio_or_orientation or "landscape").lower().strip()
    
    # If it's already a ratio-like string (contains colon), return as-is
    if ":" in val:
        return val
        
    # Otherwise, treat as orientation
    return get_aspect_ratio(val)
