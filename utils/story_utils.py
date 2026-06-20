import re
from typing import List, Dict

def count_words(text: str) -> int:
    """Simple word count."""
    return len(re.findall(r'\w+', text))
