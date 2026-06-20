"""
Genre normalization utilities.
"""

def normalize_genre(g: str) -> str:
    """Normalize genre name to core categories."""
    if not g:
        return ""

    g = g.lower().strip()
    
    # Family/Keepsake
    if any(x in g for x in ["family", "keepsake", "memoir", "personal", "poetry"]):
        return "family"
    
    # Fantasy
    if any(x in g for x in ["fantasy", "magic"]):
        return "fantasy"
    
    # Adventure/Journey
    if any(x in g for x in ["adventure", "travel", "journey"]):
        return "adventure"
    
    # Sci-Fi
    if any(x in g for x in ["sci-fi", "science"]):
        return "sci-fi"
    
    # Mystery
    if "mystery" in g:
        return "mystery"
    
    # Birthday
    if "birthday" in g:
        return "birthday"
    
    # Corporate/Business
    if any(x in g for x in ["corporate", "business"]):
        return "corporate promotion"
    
    # Wedding/Marriage
    if any(x in g for x in ["wedding", "marriage"]):
        return "marriage"
    
    # Baby Shower
    if "baby" in g:
        return "baby shower"
    
    # Housewarming
    if "housewarming" in g:
        return "housewarming"

    return g

def parse_genres(genre: str) -> list[str]:
    """Parse and normalize genre string into a list of unique normalized genres."""
    if not genre:
        return []

    # Handle multiple separators
    separators = ["+", ",", "|", "/"]
    normalized_str = genre
    for sep in separators:
        normalized_str = normalized_str.replace(sep, ",")
    
    parts = [p.strip() for p in normalized_str.split(",") if p.strip()]
    
    seen = set()
    result = []
    for p in parts:
        norm_p = normalize_genre(p)
        if norm_p and norm_p not in seen:
            seen.add(norm_p)
            result.append(norm_p)
            
    return result
