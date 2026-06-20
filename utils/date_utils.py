"""
Occasion / festival date utilities.

Static seed data covers 2023-2030.  For any year where a lunisolar date is
missing, call `warm_occasion_cache(year)` once at startup — it asks the LLM
for the full set, persists the result to occasion_cache.json, and extends the
in-memory tables on the spot.  All subsequent lookups are instant.
"""
import json
import datetime
import calendar
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_CACHE_FILE = Path(__file__).parent / "occasion_cache.json"


# ── helpers ────────────────────────────────────────────────────────────────────

def _nth_weekday(year: int, month: int, weekday: int, n: int) -> datetime.date:
    c = calendar.Calendar(firstweekday=calendar.SUNDAY)
    days = [d for w in c.monthdatescalendar(year, month)
            for d in w if d.weekday() == weekday and d.month == month]
    return days[n - 1]


def _easter(year: int) -> datetime.date:
    """Anonymous Gregorian algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    n = h + l - 7 * m + 114
    return datetime.date(year, n // 31, n % 31 + 1)


def _lk(table: dict):
    """Return a calculator that looks up a date from a mutable dict (extended at runtime)."""
    return lambda yr: table.get(yr)


# ── rule-based ─────────────────────────────────────────────────────────────────

def _mothers_day(year):       return _nth_weekday(year, 5,  calendar.SUNDAY,   2)
def _fathers_day(year):       return _nth_weekday(year, 6,  calendar.SUNDAY,   3)
def _friendship_day(year):    return _nth_weekday(year, 8,  calendar.SUNDAY,   1)
def _thanksgiving(year):      return _nth_weekday(year, 11, calendar.THURSDAY, 4)
def _labor_day_us(year):      return _nth_weekday(year, 9,  calendar.MONDAY,   1)
def _grandparents_day(year):  return _labor_day_us(year) + datetime.timedelta(days=6)
def _easter_sunday(year):     return _easter(year)
def _good_friday(year):       return _easter(year) - datetime.timedelta(days=2)
def _ash_wednesday(year):     return _easter(year) - datetime.timedelta(days=46)


# ── lunisolar seed tables (2023-2030) ──────────────────────────────────────────
# These are extended at runtime by warm_occasion_cache() / _extend_from_cache().

_HOLI: dict = {
    2023: datetime.date(2023, 3,  8),  2024: datetime.date(2024, 3, 25),
    2025: datetime.date(2025, 3, 14),  2026: datetime.date(2026, 3,  3),
    2027: datetime.date(2027, 3, 22),  2028: datetime.date(2028, 3, 11),
    2029: datetime.date(2029, 3,  1),  2030: datetime.date(2030, 3, 20),
}
_RAM_NAVAMI: dict = {
    2023: datetime.date(2023, 3, 30),  2024: datetime.date(2024, 4, 17),
    2025: datetime.date(2025, 4,  6),  2026: datetime.date(2026, 3, 27),
    2027: datetime.date(2027, 4, 15),  2028: datetime.date(2028, 4,  3),
    2029: datetime.date(2029, 3, 23),  2030: datetime.date(2030, 4, 12),
}
_RAKSHA_BANDHAN: dict = {
    2023: datetime.date(2023, 8, 30),  2024: datetime.date(2024, 8, 19),
    2025: datetime.date(2025, 8,  9),  2026: datetime.date(2026, 8, 28),
    2027: datetime.date(2027, 8, 17),  2028: datetime.date(2028, 8,  6),
    2029: datetime.date(2029, 8, 25),  2030: datetime.date(2030, 8, 14),
}
_JANMASHTAMI: dict = {
    2023: datetime.date(2023, 9,  6),  2024: datetime.date(2024, 8, 26),
    2025: datetime.date(2025, 8, 16),  2026: datetime.date(2026, 9,  3),
    2027: datetime.date(2027, 8, 24),  2028: datetime.date(2028, 8, 12),
    2029: datetime.date(2029, 8, 31),  2030: datetime.date(2030, 8, 21),
}
_GANESH_CHATURTHI: dict = {
    2023: datetime.date(2023, 9, 19),  2024: datetime.date(2024, 9,  7),
    2025: datetime.date(2025, 8, 27),  2026: datetime.date(2026, 9, 15),
    2027: datetime.date(2027, 9,  5),  2028: datetime.date(2028, 8, 23),
    2029: datetime.date(2029, 9, 11),  2030: datetime.date(2030, 9,  1),
}
_NAVRATRI: dict = {
    2023: datetime.date(2023, 10, 15), 2024: datetime.date(2024, 10,  3),
    2025: datetime.date(2025, 10,  2), 2026: datetime.date(2026,  9, 21),
    2027: datetime.date(2027, 10, 11), 2028: datetime.date(2028,  9, 29),
    2029: datetime.date(2029, 10, 18), 2030: datetime.date(2030, 10,  7),
}
_DIWALI: dict = {
    2023: datetime.date(2023, 11, 12), 2024: datetime.date(2024, 11,  1),
    2025: datetime.date(2025, 10, 20), 2026: datetime.date(2026, 11,  8),
    2027: datetime.date(2027, 10, 29), 2028: datetime.date(2028, 10, 17),
    2029: datetime.date(2029, 11,  5), 2030: datetime.date(2030, 10, 26),
}
_KARVA_CHAUTH: dict = {
    2023: datetime.date(2023, 11,  1), 2024: datetime.date(2024, 10, 20),
    2025: datetime.date(2025, 10, 10), 2026: datetime.date(2026, 10, 28),
    2027: datetime.date(2027, 10, 17), 2028: datetime.date(2028, 10,  5),
    2029: datetime.date(2029, 10, 24),
}
_CHHATH_PUJA: dict = {
    2023: datetime.date(2023, 11, 19), 2024: datetime.date(2024, 11,  7),
    2025: datetime.date(2025, 10, 28), 2026: datetime.date(2026, 11, 15),
    2027: datetime.date(2027, 11,  5), 2028: datetime.date(2028, 10, 24),
}
_UGADI: dict = {
    2023: datetime.date(2023, 3, 22),  2024: datetime.date(2024, 4,  9),
    2025: datetime.date(2025, 3, 30),  2026: datetime.date(2026, 4, 19),
    2027: datetime.date(2027, 4,  8),  2028: datetime.date(2028, 3, 27),
    2029: datetime.date(2029, 4, 15),  2030: datetime.date(2030, 4,  4),
}
_ONAM: dict = {
    2023: datetime.date(2023, 9,  8),  2024: datetime.date(2024, 9,  5),
    2025: datetime.date(2025, 8, 25),  2026: datetime.date(2026, 9, 13),
    2027: datetime.date(2027, 9,  2),  2028: datetime.date(2028, 8, 22),
    2029: datetime.date(2029, 9,  9),  2030: datetime.date(2030, 8, 30),
}
_BAISAKHI: dict = {
    2023: datetime.date(2023, 4, 14),  2024: datetime.date(2024, 4, 13),
    2025: datetime.date(2025, 4, 13),  2026: datetime.date(2026, 4, 14),
    2027: datetime.date(2027, 4, 14),  2028: datetime.date(2028, 4, 13),
    2029: datetime.date(2029, 4, 13),  2030: datetime.date(2030, 4, 14),
}
_GURU_NANAK: dict = {
    2023: datetime.date(2023, 11, 27), 2024: datetime.date(2024, 11, 15),
    2025: datetime.date(2025, 11,  5), 2026: datetime.date(2026, 11, 24),
    2027: datetime.date(2027, 11, 13), 2028: datetime.date(2028, 11,  2),
    2029: datetime.date(2029, 11, 21), 2030: datetime.date(2030, 11, 10),
}
_EID_UL_FITR: dict = {
    2023: datetime.date(2023, 4, 21),  2024: datetime.date(2024, 4, 10),
    2025: datetime.date(2025, 3, 30),  2026: datetime.date(2026, 3, 20),
    2027: datetime.date(2027, 3,  9),  2028: datetime.date(2028, 2, 26),
    2029: datetime.date(2029, 2, 14),  2030: datetime.date(2030, 2,  4),
}
_EID_UL_ADHA: dict = {
    2023: datetime.date(2023, 6, 28),  2024: datetime.date(2024, 6, 17),
    2025: datetime.date(2025, 6,  6),  2026: datetime.date(2026, 5, 27),
    2027: datetime.date(2027, 5, 16),  2028: datetime.date(2028, 5,  5),
    2029: datetime.date(2029, 4, 24),  2030: datetime.date(2030, 4, 13),
}
_MAWLID: dict = {
    2023: datetime.date(2023, 9, 27),  2024: datetime.date(2024, 9, 15),
    2025: datetime.date(2025, 9,  4),  2026: datetime.date(2026, 8, 25),
    2027: datetime.date(2027, 8, 14),  2028: datetime.date(2028, 8,  3),
    2029: datetime.date(2029, 7, 23),  2030: datetime.date(2030, 7, 12),
}
_ISLAMIC_NEW_YEAR: dict = {
    2023: datetime.date(2023, 7, 19),  2024: datetime.date(2024, 7,  7),
    2025: datetime.date(2025, 6, 26),  2026: datetime.date(2026, 6, 16),
    2027: datetime.date(2027, 6,  5),  2028: datetime.date(2028, 5, 25),
    2029: datetime.date(2029, 5, 14),  2030: datetime.date(2030, 5,  3),
}
_PASSOVER: dict = {
    2023: datetime.date(2023, 4,  5),  2024: datetime.date(2024, 4, 22),
    2025: datetime.date(2025, 4, 12),  2026: datetime.date(2026, 4,  1),
    2027: datetime.date(2027, 4, 21),  2028: datetime.date(2028, 4, 10),
    2029: datetime.date(2029, 3, 30),  2030: datetime.date(2030, 4, 17),
}
_ROSH_HASHANAH: dict = {
    2023: datetime.date(2023, 9, 15),  2024: datetime.date(2024, 10,  2),
    2025: datetime.date(2025, 9, 22),  2026: datetime.date(2026,  9, 11),
    2027: datetime.date(2027, 10,  1), 2028: datetime.date(2028,  9, 20),
    2029: datetime.date(2029,  9,  9), 2030: datetime.date(2030,  9, 27),
}
_YOM_KIPPUR: dict = {
    2023: datetime.date(2023, 9, 24),  2024: datetime.date(2024, 10, 11),
    2025: datetime.date(2025, 10,  1), 2026: datetime.date(2026,  9, 20),
    2027: datetime.date(2027, 10, 10), 2028: datetime.date(2028,  9, 29),
    2029: datetime.date(2029,  9, 18), 2030: datetime.date(2030, 10,  6),
}
_HANUKKAH: dict = {
    2023: datetime.date(2023, 12,  7), 2024: datetime.date(2024, 12, 25),
    2025: datetime.date(2025, 12, 14), 2026: datetime.date(2026, 12,  4),
    2027: datetime.date(2027, 12, 24), 2028: datetime.date(2028, 12, 12),
    2029: datetime.date(2029, 12,  1), 2030: datetime.date(2030, 12, 20),
}


# Maps the JSON cache key → the mutable in-memory table it extends.
_FESTIVAL_TABLE_MAP: dict[str, dict] = {
    "holi":             _HOLI,
    "ram_navami":       _RAM_NAVAMI,
    "raksha_bandhan":   _RAKSHA_BANDHAN,
    "janmashtami":      _JANMASHTAMI,
    "ganesh_chaturthi": _GANESH_CHATURTHI,
    "navratri":         _NAVRATRI,
    "diwali":           _DIWALI,
    "karva_chauth":     _KARVA_CHAUTH,
    "chhath_puja":      _CHHATH_PUJA,
    "ugadi":            _UGADI,
    "onam":             _ONAM,
    "baisakhi":         _BAISAKHI,
    "guru_nanak":       _GURU_NANAK,
    "eid_ul_fitr":      _EID_UL_FITR,
    "eid_ul_adha":      _EID_UL_ADHA,
    "mawlid":           _MAWLID,
    "islamic_new_year": _ISLAMIC_NEW_YEAR,
    "passover":         _PASSOVER,
    "rosh_hashanah":    _ROSH_HASHANAH,
    "yom_kippur":       _YOM_KIPPUR,
    "hanukkah":         _HANUKKAH,
}


# ── cache I/O ──────────────────────────────────────────────────────────────────

def _read_cache() -> dict:
    try:
        return json.loads(_CACHE_FILE.read_text(encoding="utf-8")) if _CACHE_FILE.exists() else {}
    except Exception:
        return {}


def _write_cache(data: dict) -> None:
    try:
        _CACHE_FILE.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    except Exception as exc:
        logger.warning("[OCCASIONS] Cache write failed: %s", exc)


def _extend_tables_from_cache() -> None:
    """Merge persisted JSON cache into the in-memory lookup tables (runs at import)."""
    for year_str, festivals in _read_cache().items():
        try:
            year = int(year_str)
        except ValueError:
            continue
        for key, date_str in festivals.items():
            table = _FESTIVAL_TABLE_MAP.get(key)
            if table is not None and year not in table:
                try:
                    table[year] = datetime.date.fromisoformat(date_str)
                except ValueError:
                    pass


_extend_tables_from_cache()  # extend tables on every import


# ── dynamic LLM fetch ──────────────────────────────────────────────────────────

def _build_date_prompt(year: int, keys: list) -> str:
    key_list = "\n".join(f"- {k}" for k in keys)
    return (
        f"Return the exact Gregorian dates for these lunisolar/religious festivals in {year}.\n"
        "Output ONLY a valid JSON object. Keys are the identifiers below; values are ISO dates (YYYY-MM-DD).\n"
        "Use: Saudi Arabia standard for Islamic dates; Vaishnava/North India standard for Hindu dates.\n\n"
        f"Keys:\n{key_list}\n\n"
        f'Example: {{"holi": "{year}-03-14", "diwali": "{year}-10-20"}}'
    )


async def warm_occasion_cache(year: int = None) -> None:
    """
    Ensure all lunisolar festival dates for `year` are cached.

    Call once during app lifespan (e.g. FastAPI startup) for the current year.
    No-op if the year is already fully covered by the seed data or a prior fetch.
    """
    if year is None:
        year = datetime.date.today().year

    missing = [k for k, t in _FESTIVAL_TABLE_MAP.items() if year not in t]
    if not missing:
        return

    logger.info("[OCCASIONS] Fetching %d dates for %d via LLM", len(missing), year)
    try:
        from core.llm import call_llm
        resp = await call_llm(
            model="openai/gpt-4o-mini",
            messages=[{"role": "user", "content": _build_date_prompt(year, missing)}],
            temperature=0,
            purpose="occasion_dates",
            max_retries=2,
        )
        raw = resp.choices[0].message.content.strip()
        # Strip ```json ... ``` fences if the model wraps its output
        if raw.startswith("```"):
            parts = raw.split("```")
            raw = parts[1].lstrip("json").strip() if len(parts) >= 3 else parts[-1].strip()
        fetched: dict = json.loads(raw)
    except Exception as exc:
        logger.error("[OCCASIONS] LLM fetch failed for %d: %s", year, exc)
        return

    # Persist to disk
    cache = _read_cache()
    cache.setdefault(str(year), {}).update(fetched)
    _write_cache(cache)

    # Extend in-memory tables immediately so the rest of this request benefits
    for key, date_str in fetched.items():
        table = _FESTIVAL_TABLE_MAP.get(key)
        if table is not None:
            try:
                table[year] = datetime.date.fromisoformat(date_str)
            except ValueError:
                pass

    logger.info("[OCCASIONS] Cached %d dates for %d", len(fetched), year)


# ── main registry ──────────────────────────────────────────────────────────────

SEASONAL_OCCASIONS_CALCULATORS: dict = {

    # Global / International days ──────────────────────────────────────────────
    "🎆  New Year":                     lambda yr: datetime.date(yr,  1,  1),
    "🎗️  World Cancer Day":             lambda yr: datetime.date(yr,  2,  4),
    "💝  Valentine's Day":              lambda yr: datetime.date(yr,  2, 14),
    "♀️  International Women's Day":    lambda yr: datetime.date(yr,  3,  8),
    "🍀  St. Patrick's Day":            lambda yr: datetime.date(yr,  3, 17),
    "🤡  April Fools' Day":             lambda yr: datetime.date(yr,  4,  1),
    "💙  World Autism Day":             lambda yr: datetime.date(yr,  4,  2),
    "❤️  World Health Day":             lambda yr: datetime.date(yr,  4,  7),
    "👫  Siblings Day":                 lambda yr: datetime.date(yr,  4, 10),
    "🌍  Earth Day":                    lambda yr: datetime.date(yr,  4, 22),
    "💪  International Labour Day":     lambda yr: datetime.date(yr,  5,  1),
    "⭐  Star Wars Day":                lambda yr: datetime.date(yr,  5,  4),
    "🌿  World Environment Day":        lambda yr: datetime.date(yr,  6,  5),
    "🩸  World Blood Donor Day":        lambda yr: datetime.date(yr,  6, 14),
    "🧘  International Yoga Day":       lambda yr: datetime.date(yr,  6, 21),
    "🌐  World Population Day":         lambda yr: datetime.date(yr,  7, 11),
    "📸  World Photography Day":        lambda yr: datetime.date(yr,  8, 19),
    "🕊️  International Day of Peace":   lambda yr: datetime.date(yr,  9, 21),
    "🐾  World Animal Day":             lambda yr: datetime.date(yr, 10,  4),
    "🧠  World Mental Health Day":      lambda yr: datetime.date(yr, 10, 10),
    "🌾  World Food Day":               lambda yr: datetime.date(yr, 10, 16),
    "🎃  Halloween":                    lambda yr: datetime.date(yr, 10, 31),
    "💛  World Kindness Day":           lambda yr: datetime.date(yr, 11, 13),
    "♂️  International Men's Day":      lambda yr: datetime.date(yr, 11, 19),
    "👦  Universal Children's Day":     lambda yr: datetime.date(yr, 11, 20),
    "🎀  World AIDS Day":               lambda yr: datetime.date(yr, 12,  1),
    "✊  Human Rights Day":             lambda yr: datetime.date(yr, 12, 10),
    "🎄  Christmas":                    lambda yr: datetime.date(yr, 12, 25),

    # Relationship / Social days ───────────────────────────────────────────────
    "💖  Mother's Day":                 _mothers_day,
    "👨‍👧  Father's Day":                 _fathers_day,
    "🤝  Friendship Day":               _friendship_day,
    "👴  Grandparents Day":             _grandparents_day,

    # Western / US days ────────────────────────────────────────────────────────
    "🇺🇸  Independence Day (US)":       lambda yr: datetime.date(yr,  7,  4),
    "🦃  Thanksgiving":                 _thanksgiving,
    "👷  Labor Day (US)":               _labor_day_us,

    # Christian festivals ──────────────────────────────────────────────────────
    "✝️  Ash Wednesday":                _ash_wednesday,
    "✝️  Good Friday":                  _good_friday,
    "🐣  Easter Sunday":                _easter_sunday,

    # Indian national days ─────────────────────────────────────────────────────
    "🔥  Lohri":                        lambda yr: datetime.date(yr,  1, 13),
    "🪁  Makar Sankranti / Pongal":     lambda yr: datetime.date(yr,  1, 14),
    "🇮🇳  Republic Day":                 lambda yr: datetime.date(yr,  1, 26),
    "⚖️  Ambedkar Jayanti":             lambda yr: datetime.date(yr,  4, 14),
    "🇮🇳  Independence Day (India)":     lambda yr: datetime.date(yr,  8, 15),
    "🍎  Teacher's Day":                lambda yr: datetime.date(yr,  9,  5),
    "🕊️  Gandhi Jayanti":               lambda yr: datetime.date(yr, 10,  2),
    "👶  Children's Day (India)":        lambda yr: datetime.date(yr, 11, 14),

    # Hindu festivals ──────────────────────────────────────────────────────────
    "🎨  Holi":                         _lk(_HOLI),
    "🪷  Ram Navami":                   _lk(_RAM_NAVAMI),
    "🧡  Raksha Bandhan":               _lk(_RAKSHA_BANDHAN),
    "🦚  Janmashtami":                  _lk(_JANMASHTAMI),
    "🐘  Ganesh Chaturthi":             _lk(_GANESH_CHATURTHI),
    "🌺  Navratri":                     _lk(_NAVRATRI),
    "🪔  Diwali":                       _lk(_DIWALI),
    "🌙  Karva Chauth":                 _lk(_KARVA_CHAUTH),
    "☀️  Chhath Puja":                  _lk(_CHHATH_PUJA),
    "🌸  Ugadi / Gudi Padwa":           _lk(_UGADI),
    "🎊  Onam":                         _lk(_ONAM),

    # Sikh festivals ───────────────────────────────────────────────────────────
    "🌾  Baisakhi":                     _lk(_BAISAKHI),
    "🪯  Guru Nanak Jayanti":           _lk(_GURU_NANAK),

    # Islamic festivals ────────────────────────────────────────────────────────
    "🌙  Eid ul-Fitr":                  _lk(_EID_UL_FITR),
    "🐑  Eid ul-Adha":                  _lk(_EID_UL_ADHA),
    "☪️  Mawlid al-Nabi":              _lk(_MAWLID),
    "🕌  Islamic New Year":             _lk(_ISLAMIC_NEW_YEAR),

    # Jewish festivals ─────────────────────────────────────────────────────────
    "🍷  Passover":                     _lk(_PASSOVER),
    "🎺  Rosh Hashanah":                _lk(_ROSH_HASHANAH),
    "🙏  Yom Kippur":                   _lk(_YOM_KIPPUR),
    "🕎  Hanukkah":                     _lk(_HANUKKAH),
}


# ── occasion catalog ──────────────────────────────────────────────────────────
# Occasions that are always shown regardless of the date window.
# These never go out of season (birthday, graduation, etc.)
ALWAYS_ACTIVE_OCCASIONS: dict = {
    "🎂  Birthday":   ("My child",  "I want to celebrate who they are becoming",        "Triumphant and proud"),
    "🎓  Graduation": ("My child",  "I want to celebrate who they are becoming",        "Triumphant and proud"),
    "✨  Just love":   None,
    "💫  Anniversary": ("My partner",  "I want to celebrate our journey together",             "Warm and tender")
}

# Auto-fill values for every entry in SEASONAL_OCCASIONS_CALCULATORS.
# Tuple: (auto_q1, auto_q2, auto_q4).  None means freeform (no pre-fill).
OCCASION_AUTOFILL: dict = {
    # Global / International
    "🎆  New Year":                     ("My family",       "I want to celebrate new beginnings together",              "Warm and tender"),
    "💝  Valentine's Day":              ("My partner",      "I want to bring back tenderness and warmth",               "Quiet and deeply intimate"),
    "♀️  International Women's Day":    ("Someone I admire","I want to celebrate the strength they carry",              "Triumphant and proud"),
    "🍀  St. Patrick's Day":            ("My family",       "I want to capture the fun and spirit of this day",         "Playful and adventurous"),
    "🌍  Earth Day":                    None,
    "💪  International Labour Day":     None,
    "⭐  Star Wars Day":                ("My child",        "I want to celebrate what we geek out about together",      "Playful and adventurous"),
    "🎃  Halloween":                    ("My child",        "I want to celebrate the magic of this night",              "Playful and adventurous"),
    "🦃  Thanksgiving":                 ("My family",       "I want to express gratitude for what we share",            "Warm and tender"),
    "🎄  Christmas":                    ("My family",       "I want to capture the magic of this season",               "Warm and tender"),
    "👫  Siblings Day":                 ("My sibling",      "I want to honor the bond between us",                     "Warm and tender"),

    # Relationship / Social
    "💖  Mother's Day":                 ("My parents",      "I want to express gratitude I never said clearly",         "Warm and tender"),
    "👨‍👧  Father's Day":                 ("My parents",      "I want to honor the sacrifices they made",                 "Triumphant and proud"),
    "🤝  Friendship Day":               ("My best friend",  "I want to thank them for always showing up",               "Warm and tender"),
    "👴  Grandparents Day":             ("My grandparent",  "I want to honor the wisdom they have shared with me",      "Bittersweet and nostalgic"),

    # Christian
    "🐣  Easter Sunday":                ("My family",       "I want to celebrate renewal and new beginnings",           "Warm and tender"),

    # Indian national
    "🔥  Lohri":                        ("My family",       "I want to celebrate this festival of warmth together",     "Warm and tender"),
    "🪁  Makar Sankranti / Pongal":     ("My family",       "I want to celebrate the harvest season together",          "Warm and tender"),
    "👶  Children's Day (India)":        ("My child",        "I want to celebrate the wonder of their childhood",        "Playful and adventurous"),
    "🍎  Teacher's Day":                ("Someone I miss",  "I want to hold on to what they meant to me",               "Bittersweet and nostalgic"),
    "🇮🇳  Republic Day":                 None,
    "🇮🇳  Independence Day (India)":     None,
    "🕊️  Gandhi Jayanti":               None,
    "⚖️  Ambedkar Jayanti":             None,

    # Hindu
    "🎨  Holi":                         ("My family",       "I want to celebrate our joy and colours together",         "Playful and adventurous"),
    "🪷  Ram Navami":                   ("My family",       "I want to celebrate this sacred occasion together",        "Warm and tender"),
    "🧡  Raksha Bandhan":               ("My sibling",      "I want to honor the bond between us",                     "Warm and tender"),
    "🦚  Janmashtami":                  ("My family",       "I want to celebrate this sacred day together",             "Magical and wonder-filled"),
    "🐘  Ganesh Chaturthi":             ("My family",       "I want to celebrate new beginnings together",              "Warm and tender"),
    "🌺  Navratri":                     ("My family",       "I want to capture the spirit of this celebration",         "Playful and adventurous"),
    "🪔  Diwali":                       ("My family",       "I want to celebrate the light we bring to each other",     "Warm and tender"),
    "🌙  Karva Chauth":                 ("My partner",      "I want to honor our love and devotion",                    "Quiet and deeply intimate"),
    "☀️  Chhath Puja":                  ("My family",       "I want to honor our faith and togetherness",               "Warm and tender"),
    "🌸  Ugadi / Gudi Padwa":           ("My family",       "I want to celebrate our new year and new beginnings",      "Warm and tender"),
    "🎊  Onam":                         ("My family",       "I want to celebrate our harvest and togetherness",         "Warm and tender"),

    # Sikh
    "🌾  Baisakhi":                     ("My family",       "I want to celebrate this harvest and new year together",   "Playful and adventurous"),
    "🪯  Guru Nanak Jayanti":           ("My family",       "I want to honor our faith and heritage",                   "Warm and tender"),

    # Islamic
    "🌙  Eid ul-Fitr":                  ("My family",       "I want to celebrate this blessed day together",            "Warm and tender"),
    "🐑  Eid ul-Adha":                  ("My family",       "I want to honor our faith and togetherness",               "Warm and tender"),
    "☪️  Mawlid al-Nabi":              ("My family",       "I want to celebrate the Prophet's legacy with love",       "Warm and tender"),
    "🕌  Islamic New Year":             ("My family",       "I want to welcome the new year with gratitude",            "Warm and tender"),

    # Jewish
    "🍷  Passover":                     ("My family",       "I want to celebrate our story and freedom",                "Triumphant and proud"),
    "🎺  Rosh Hashanah":                ("My family",       "I want to celebrate the new year together",                "Warm and tender"),
    "🙏  Yom Kippur":                   ("My family",       "I want to reflect on what matters most to us",             "Bittersweet and nostalgic"),
    "🕎  Hanukkah":                     ("My family",       "I want to celebrate the miracle of light together",        "Warm and tender"),

    # US / Western
    "🇺🇸  Independence Day (US)":       ("My family",       "I want to celebrate freedom and togetherness",             "Triumphant and proud"),
    "👷  Labor Day (US)":               None,

    # International awareness days (freeform — no personal auto-fill)
    "🎗️  World Cancer Day":             None,
    "💙  World Autism Day":             None,
    "❤️  World Health Day":             None,
    "💪  International Labour Day":     None,
    "🌿  World Environment Day":        None,
    "🩸  World Blood Donor Day":        None,
    "🧘  International Yoga Day":       None,
    "🌐  World Population Day":         None,
    "📸  World Photography Day":        None,
    "🕊️  International Day of Peace":   None,
    "🐾  World Animal Day":             None,
    "🧠  World Mental Health Day":      None,
    "🌾  World Food Day":               None,
    "💛  World Kindness Day":           None,
    "♂️  International Men's Day":      None,
    "👦  Universal Children's Day":     None,
    "🎀  World AIDS Day":               None,
    "✊  Human Rights Day":             None,

    # Christian (non-story occasions)
    "✝️  Ash Wednesday":                None,
    "✝️  Good Friday":                  None,
}


# ── query functions ────────────────────────────────────────────────────────────

def _candidate_dates(calculator, current_year: int) -> list:
    dates = []
    for year in (current_year - 1, current_year, current_year + 1):
        try:
            d = calculator(year)
            if d is not None:
                dates.append(d)
        except Exception:
            pass
    return dates


def get_upcoming_occasions(
    current_date: datetime.date = None,
    days_before: int = 30,
    days_after: int = 2,
) -> dict:
    """
    Return all occasions currently active or within the upcoming window.

    Result is sorted by ascending date:
        { "🪔  Diwali": {"date": date(...), "days_until": 12}, ... }

    days_until is negative if the occasion just passed (within days_after window).
    Note: lunisolar dates rely on the in-memory tables; call warm_occasion_cache()
    at startup to guarantee the current year is populated.
    """
    if current_date is None:
        current_date = datetime.date.today()

    active = {}
    for name, calc in SEASONAL_OCCASIONS_CALCULATORS.items():
        for d in _candidate_dates(calc, current_date.year):
            if d - datetime.timedelta(days=days_before) <= current_date <= d + datetime.timedelta(days=days_after):
                active[name] = {"date": d, "days_until": (d - current_date).days}
                break

    return dict(sorted(active.items(), key=lambda kv: kv[1]["date"]))


def is_occasion_active(
    occasion_name: str,
    current_date: datetime.date = None,
    days_before: int = 30,
    days_after: int = 2,
) -> bool:
    """
    Return True if the occasion is within the active window.
    Non-seasonal occasions (e.g. Birthday) always return True.
    """
    if current_date is None:
        current_date = datetime.date.today()

    calc = SEASONAL_OCCASIONS_CALCULATORS.get(occasion_name)
    if not calc:
        return True

    for d in _candidate_dates(calc, current_date.year):
        if d - datetime.timedelta(days=days_before) <= current_date <= d + datetime.timedelta(days=days_after):
            return True

    return False


def get_active_occasion_catalog(
    current_date: datetime.date = None,
    days_before: int = 30,
    days_after: int = 2,
) -> list[dict]:
    """
    Return the full list of occasions to show at /quick/occasions.

    Each item is a dict with keys: occasion, auto_q1, auto_q2, auto_q4.
    Order: always-active occasions first, then seasonal occasions sorted
    by how close they are (soonest first).
    """
    if current_date is None:
        current_date = datetime.date.today()

    items = []

    # Always-active (Birthday, Graduation, Just love, etc.)
    for name, autofill in ALWAYS_ACTIVE_OCCASIONS.items():
        q1, q2, q4 = autofill if autofill else (None, None, None)
        items.append({"occasion": name, "auto_q1": q1, "auto_q2": q2, "auto_q4": q4})

    # Seasonal — only those within the window, sorted by date
    upcoming = get_upcoming_occasions(current_date, days_before, days_after)
    for name in upcoming:
        autofill = OCCASION_AUTOFILL.get(name)
        q1, q2, q4 = autofill if autofill else (None, None, None)
        items.append({"occasion": name, "auto_q1": q1, "auto_q2": q2, "auto_q4": q4})

    return items


# ── personal milestone helpers (birthday / anniversary / graduation) ──────────

def format_ordinal(n: int) -> str:
    """1 → '1st', 2 → '2nd', 3 → '3rd', 11/12/13 → '11th'…'13th', 21 → '21st'."""
    if 10 <= n % 100 <= 13:
        return f"{n}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def format_display_date(d: datetime.date) -> str:
    """date(2026, 6, 14) → 'June 14, 2026'."""
    return f"{calendar.month_name[d.month]} {d.day}, {d.year}"


def _same_month_day(original: datetime.date, year: int) -> datetime.date:
    """The original date's month/day in `year`; Feb 29 falls back to Feb 28."""
    try:
        return datetime.date(year, original.month, original.day)
    except ValueError:
        return datetime.date(year, 2, 28)


def compute_milestone(
    original_date: datetime.date,
    current_date: datetime.date = None,
) -> dict | None:
    """
    Milestone info for a personal date (birth / wedding / graduation date).

    Returns None if original_date is in the future, otherwise:
        {
          "years": int,            # full years at the next occurrence (or today)
          "ordinal": str,          # "7th"
          "next_occurrence": date, # today if the occasion is today, else upcoming
          "is_today": bool,
          "days_until": int,
        }
    """
    if current_date is None:
        current_date = datetime.date.today()
    if original_date > current_date:
        return None

    this_year = _same_month_day(original_date, current_date.year)
    if this_year >= current_date:
        next_occurrence = this_year
    else:
        next_occurrence = _same_month_day(original_date, current_date.year + 1)

    years = next_occurrence.year - original_date.year
    return {
        "years": years,
        "ordinal": format_ordinal(years),
        "next_occurrence": next_occurrence,
        "is_today": next_occurrence == current_date,
        "days_until": (next_occurrence - current_date).days,
    }
