from __future__ import annotations
import functools
import orjson
from async_lru import alru_cache

from story_mode.config import settings
from story_mode.utils import _call_chip_api
from core.http_client import get_http_client


# ─────────────────────────────────────────────────────────────────────────────
# CONSTANTS & GLOBALS
# ─────────────────────────────────────────────────────────────────────────────

_JUST_LOVE = "✨  Just love"

_MYSELF_BASE = (
    "\nCRITICAL — SELF-STORY: The person making this story IS the recipient. "
    "They are writing a story about and FOR themselves — not for another person. "
)

_MYSELF_NOTES = {
    "q2": "Every chip must point INWARD: self-compassion, healing old wounds, forgiving themselves, celebrating their own growth, reclaiming lost parts of themselves. Never phrase chips as if they are writing about or toward someone else. 'I want to...' must always refer to something the maker wants FOR or FROM themselves.",
    "q4": "Tones must reflect the inner emotional landscape of a person turning toward themselves: self-reckoning, quiet self-compassion, honest tenderness, bittersweet pride, the courage to face one's own story. Do NOT generate tones that imply a two-person relationship dynamic.",
    "q5": "Settings must be places where the maker had significant moments ALONE with themselves — a room they cried in, a crossroads they stood at, a journey taken alone, a moment of private realisation. There is no 'shared history' with another person.",
    "q6": "Quirks must be self-directed personality traits — the things they do when alone, their private habits, tendencies, self-talk patterns, ways they process emotion. Avoid traits framed around how they treat others.",
    "q7": "The inner journey must be entirely inward — a transformation the person goes through within themselves: releasing self-judgment, embracing their own story, becoming who they always were. No external relationship arc.",
    "q8": "The ending feel must be something the reader feels about THEMSELVES after closing the book — seen by themselves, at peace with their own story, free from self-judgment. Not about another person."
}

_RELATIONSHIP_NOTES = {
    "My child":              "a parent's love for their child — protective, proud, sometimes afraid of losing closeness",
    "My partner":            "the complexity of romantic partnership — gratitude, longing, vulnerability, shared history",
    "My best friend":        "the irreplaceable bond of deep friendship — showing up, growing apart, coming back",
    "My parents":            "adult children's complicated love for parents — gratitude mixed with distance or unspoken things",
    "My pet":                "the pure, wordless devotion of a pet relationship — comfort, presence, unconditional love",
    "My work team":          "professional bonds built under pressure — trust, shared sacrifice, collective achievement",
    "Myself":                "the relationship with one's own self — healing, forgiveness, becoming, self-compassion",
    "Someone I miss":        "grief or absence — processing loss, holding memory, letting go with love",
    "Someone who hurt me":   "complex healing — reclaiming power, seeking closure, choosing peace over resentment",
    "A new person in my life": "hopeful uncertainty — wanting to be known, building trust carefully, the excitement of beginning",
}


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _clean_occasion(occasion: str) -> str:
    """Strip emoji prefix from occasion label, return empty string for special values."""
    if not occasion or occasion == _JUST_LOVE or occasion == settings.BEDTIME_OCCASION:
        return ""
    parts = occasion.strip().split("  ", 1)
    return parts[1].strip() if len(parts) == 2 else occasion.strip()


def _just_love_line(q1: str) -> str:
    """Return a soft occasion note when the occasion is '✨ Just love' (no specific event)."""
    return (
        "The occasion is pure, intentional self-love — no external event, "
        "just a person choosing to honour and celebrate themselves.\n"
    ) if q1 == "Myself" else (
        "The occasion is pure, unconditional love — no specific event, "
        "just an act of love for its own sake.\n"
    )


def _myself_note(step: str) -> str:
    """
    Returns a CRITICAL instruction block to append to rel_note (or the system prompt)
    whenever q1 == 'Myself', preventing the AI from generating interpersonal/couple chips.
    """
    return _MYSELF_BASE + _MYSELF_NOTES.get(step, "")


@alru_cache(maxsize=256)
async def _infer_rel_note(q1: str) -> str:
    """
    Use GPT-4o-mini to infer the emotional context of a custom relationship label.

    Cached by q1 string — fires once per unique value per server lifetime.
    Used only when q1 is NOT in the hand-crafted relationship_notes dict.
    Falls back to a generic string if the API call fails.
    """
    system = settings.PROMPT_CHIPS_REL_NOTE_SYSTEM
    try:
        client = await get_http_client()
        resp = await client.post(
            settings.OPENROUTER_URL,
            headers={
                "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://ghost.app",
                "X-Title": "Ghost RelNote Inference",
            },
            json={
                "model": settings.CHIP_MODEL,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user",   "content": f"Relationship label: '{q1}'"},
                ],
                "temperature": 0.4,
                "max_tokens": 80,
            },
            timeout=10.0,
        )
        resp.raise_for_status()
        resp_data = orjson.loads(resp.content)
        note = resp_data.get("choices", [{}])[0].get("message", {}).get("content", "").strip().strip('"')
        if note:
            print(f"[RelNote] Inferred for '{q1}': {note}")
            return note
    except Exception as exc:
        print(f"[RelNote] LLM inference failed for '{q1}': {exc}")

    return (
        f"a meaningful personal bond with {q1.lower()} — "
        f"the closeness, shared history, and emotional dynamics specific to this relationship"
    )


def _aud_label(audience: str) -> str:
    if not audience: return "an adult"
    if "Kids" in audience:   return "a child"
    if "Senior" in audience: return "a senior"
    return "an adult"


# ─────────────────────────────────────────────────────────────────────────────
# Q1 — WHO IS THIS FOR? CHIPS
# ─────────────────────────────────────────────────────────────────────────────

async def gen_q1_chips(occasion: str = "") -> list[str]:
    """Generate 8 dynamic relationship choices for Step 1 based on the occasion."""
    occasion_clean = _clean_occasion(occasion)
    
    if not occasion_clean or occasion == _JUST_LOVE:
        return settings.Q1_CHOICES

    system = settings.PROMPT_CHIPS_Q1_SYSTEM
    user = settings.PROMPT_CHIPS_Q1_USER.format(
        occasion=occasion,
        occasion_clean=occasion_clean
    )
    return await _call_chip_api(system, user, n=8) or settings.Q1_CHOICES


# ─────────────────────────────────────────────────────────────────────────────
# Q2 — REASON CHIPS
# ─────────────────────────────────────────────────────────────────────────────

async def gen_q2_chips(q1: str, audience: str, occasion: str = "") -> list[str]:
    """Generate 8 emotional reason chips for Step 2 (Why are you making this story?)."""
    if not q1:
        return settings.Q2_FALLBACK

    rel_note = _RELATIONSHIP_NOTES.get(q1) or await _infer_rel_note(q1)
    occasion_clean = _clean_occasion(occasion)
    system = settings.PROMPT_CHIPS_Q2_SYSTEM

    # ── Self-story guard ──────────────────────────────────────────────────────
    if q1 == "Myself":
        rel_note += _myself_note("q2")
        system = system.rstrip() + _myself_note("q2")

    if not occasion_clean and occasion == _JUST_LOVE:
        occasion_line = _just_love_line(q1)
        occasion_rule = "- Chips must feel rooted in a pure, unconditional act of love with no specific occasion"
        system = system.rstrip() + (
            "\nOCCASION CONTEXT: This story is being made as an act of pure, intentional self-love — "
            "no external event, just a person choosing to honour themselves. "
            "Chips must reflect this self-directed love, not love for or from another person."
            if q1 == "Myself" else
            "\nOCCASION CONTEXT: This story is made as a pure, unconditional act of love — "
            "no specific event or occasion, just love expressed for its own sake."
        )
    elif occasion_clean:
        occasion_line = (
            f"This story is being made for the occasion of: '{occasion_clean}'. "
            f"The reasons should feel emotionally specific to what this occasion stirs — "
            f"not just what fits the relationship in general.\n"
        )
        occasion_rule = f"- Chips must feel rooted in the occasion '{occasion_clean}' above — not just the relationship in general"
    else:
        occasion_line = ""
        occasion_rule = "- Vary the emotional register: mix celebration, healing, longing, gratitude, apology, and hope"

    user = settings.PROMPT_CHIPS_Q2_USER.format(
        q1=q1,         recipient=q1,
        audience=audience,
        aud_label=_aud_label(audience),
        rel_note=rel_note,
        occasion=occasion,
        occasion_clean=occasion_clean,
        occasion_line=occasion_line,
        occasion_rule=occasion_rule
    )
    return await _call_chip_api(system, user, n=8) or settings.Q2_FALLBACK


# ─────────────────────────────────────────────────────────────────────────────
# Q4 — TONE CHIPS
# ─────────────────────────────────────────────────────────────────────────────

async def gen_q4_chips(q1: str, q2: str, audience: str, occasion: str = "") -> list[str]:
    """Generate 8 emotional tone chips for Step 4."""
    if not q1 or not q2:
        return settings.Q4_FALLBACK

    occasion_clean = _clean_occasion(occasion)
    system = settings.PROMPT_CHIPS_Q4_SYSTEM

    if q1 == "Myself":
        system = system.rstrip() + _myself_note("q4")

    user = settings.PROMPT_CHIPS_Q4_USER.format(
        q1=q1,         recipient=q1,
        q2=q2,         reason=q2,
        audience=audience,
        aud_label=_aud_label(audience),
        occasion=occasion,
        occasion_clean=occasion_clean,
        occasion_fragment=f" on the occasion of {occasion_clean}" if occasion_clean else ""
    )
    return await _call_chip_api(system, user, n=8) or settings.Q4_FALLBACK


# ─────────────────────────────────────────────────────────────────────────────
# Q5 — SETTING CHIPS
# ─────────────────────────────────────────────────────────────────────────────

async def gen_q5_chips(q1: str, q2: str, q4: str, occasion: str = "", audience: str = "") -> list[str]:
    """Generate 8 real-life setting chips for Step 5."""
    if not q1 or not q2:
        return settings.Q5_FALLBACK

    occasion_clean = _clean_occasion(occasion)
    system = settings.PROMPT_CHIPS_Q5_SYSTEM

    if q1 == "Myself":
        system = system.rstrip() + _myself_note("q5")

    user = settings.PROMPT_CHIPS_Q5_USER.format(
        q1=q1,         recipient=q1,
        q2=q2,         reason=q2,
        q4=q4,         tone=q4,
        audience=audience,
        aud_label=_aud_label(audience),
        occasion=occasion,
        occasion_clean=occasion_clean,
        occasion_line=f"Occasion: {occasion_clean}.\n" if occasion_clean else ""
    )
    return await _call_chip_api(system, user, n=8) or settings.Q5_FALLBACK


# ─────────────────────────────────────────────────────────────────────────────
# Q6 — QUIRK CHIPS
# ─────────────────────────────────────────────────────────────────────────────

async def gen_q6_chips(q1: str, q2: str, q4: str, q5: str = "", audience: str = "", occasion: str = "") -> list[str]:
    """Generate 15 personality quirk chips for Step 6."""
    if not q1 or not q2:
        return settings.Q6_FALLBACK

    occasion_clean = _clean_occasion(occasion)
    system = settings.PROMPT_CHIPS_Q6_SYSTEM

    if q1 == "Myself":
        system = system.rstrip() + _myself_note("q6")

    user = settings.PROMPT_CHIPS_Q6_USER.format(
        q1=q1,         recipient=q1,
        q2=q2,         reason=q2,
        q4=q4,         tone=q4,
        q5=q5,         setting=q5,
        audience=audience,
        aud_label=_aud_label(audience),
        occasion=occasion,
        occasion_clean=occasion_clean,
        occasion_line=f"Occasion: '{occasion_clean}'. " if occasion_clean else ""
    )
    return await _call_chip_api(system, user, n=15) or settings.Q6_FALLBACK


# ─────────────────────────────────────────────────────────────────────────────
# Q7 — INNER JOURNEY CHIPS
# ─────────────────────────────────────────────────────────────────────────────

async def gen_q7_chips(q1: str, q2: str, q4: str, q5: str, audience: str = "", occasion: str = "") -> list[str]:
    """Generate 8 inner journey chips for Step 7."""
    if not q1 or not q2:
        return settings.Q7_FALLBACK

    occasion_clean = _clean_occasion(occasion)
    system = settings.PROMPT_CHIPS_Q7_SYSTEM

    if q1 == "Myself":
        system = system.rstrip() + _myself_note("q7")

    user = settings.PROMPT_CHIPS_Q7_USER.format(
        q1=q1,         recipient=q1,
        q2=q2,         reason=q2,
        q4=q4,         tone=q4,
        q5=q5,         setting=q5,
        audience=audience,
        aud_label=_aud_label(audience),
        occasion=occasion,
        occasion_clean=occasion_clean,
        occasion_line=f"Occasion: '{occasion_clean}'. Journey must feel appropriate for this occasion.\n" if occasion_clean else ""
    )
    return await _call_chip_api(system, user, n=8) or settings.Q7_FALLBACK


# ─────────────────────────────────────────────────────────────────────────────
# Q8 — ENDING FEEL CHIPS
# ─────────────────────────────────────────────────────────────────────────────

async def gen_q8_chips(q1: str, q2: str, q4: str, q5: str, q7: str, audience: str = "", occasion: str = "") -> list[str]:
    """Generate 8 ending-feel chips for Step 8."""
    if not q1 or not q2:
        return settings.Q8_FALLBACK

    occasion_clean = _clean_occasion(occasion)
    system = settings.PROMPT_CHIPS_Q8_SYSTEM

    if q1 == "Myself":
        system = system.rstrip() + _myself_note("q8")

    user = settings.PROMPT_CHIPS_Q8_USER.format(
        q1=q1,         recipient=q1,
        q2=q2,         reason=q2,
        q4=q4,         tone=q4,
        q5=q5,         setting=q5,
        q7=q7,         journey=q7,
        audience=audience,
        aud_label=_aud_label(audience),
        occasion=occasion,
        occasion_clean=occasion_clean,
        occasion_line=f"Occasion: '{occasion_clean}'. Ending should feel emotionally congruent with this occasion.\n" if occasion_clean else ""
    )
    return await _call_chip_api(system, user, n=8) or settings.Q8_FALLBACK

