"""
MongoDB Connection and Collections
"""
import ast
import json
import logging
import time
from motor.motor_asyncio import AsyncIOMotorClient
from jinja2 import Template
from core.config import settings

logger = logging.getLogger("storybook_api")

_client = None
_db = None

class CollectionProxy:
    def __init__(self, name):
        self.name = name

    def _get_collection(self):
        global _client, _db
        if _client is None:
            _client = AsyncIOMotorClient(settings.MONGO_URI)
            _db = _client["storybook"]
        return _db[self.name]

    def __getattr__(self, item):
        return getattr(self._get_collection(), item)

    def __getitem__(self, item):
        return self._get_collection()[item]

# Collections
styles_collection = CollectionProxy("user_writing_styles")
characters_collection = CollectionProxy("characters")
prompts_collection = CollectionProxy("prompts")
functions_collection = CollectionProxy("functions")

class DBProxy:
    def __getitem__(self, name):
        global _client, _db
        if _client is None:
            _client = AsyncIOMotorClient(settings.MONGO_URI)
            _db = _client["storybook"]
        return _db[name]
        
    def __getattr__(self, item):
        global _client, _db
        if _client is None:
            _client = AsyncIOMotorClient(settings.MONGO_URI)
            _db = _client["storybook"]
        return getattr(_db, item)

db = DBProxy()

async def ensure_indexes():
    """Create all required MongoDB indexes. Called once at app startup."""
    import asyncio
    client = AsyncIOMotorClient(settings.MONGO_URI)
    try:
        sb = client["storybook"]
        results = await asyncio.gather(
            sb["prompts"].create_index(
                [("key", 1), ("active", 1), ("version", -1)],
                background=True,
            ),
            sb["user_writing_styles"].create_index(
                "generated_at",
                expireAfterSeconds=60 * 60 * 24 * 90,
                background=True,
            ),
            sb["characters"].create_index(
                [("user_id", 1), ("character_id", 1)],
                unique=True,
                background=True,
            ),
            return_exceptions=True,
        )
        for r in results:
            if isinstance(r, Exception):
                code = getattr(r, "code", None)
                if code == 85:
                    pass  # IndexOptionsConflict — index already exists, nothing to do
                else:
                    logger.warning(f"[DB] Index creation issue (non-fatal): {r}")
        logger.info("[DB] Indexes ensured.")
    except Exception as exc:
        logger.warning(f"[DB] Index setup failed (non-fatal): {exc}")
    finally:
        client.close()

# Prompt Registry Functions
# Cached stores with TTL
_CACHE = {} 
_CACHE_TTL = 30 # 5 minutes

async def get_prompt(key: str) -> str:
    """Get active prompt template by key with 5-min TTL cache"""
    now = time.time()
    if key in _CACHE and (now - _CACHE[key]["timestamp"]) < _CACHE_TTL:
        return _CACHE[key]["content"]

    doc = await prompts_collection.find_one(
        {"key": key, "active": True},
        sort=[("version", -1)]
    )
    if not doc:
        # Fallback to expired cache if DB fails or prompt deleted
        if key in _CACHE: return _CACHE[key]["content"]
        raise RuntimeError(f"Prompt not found: {key}")
    
    content = doc["content"]
    _CACHE[key] = {"content": content, "timestamp": now}
    return content

async def render_prompt(key: str, fallback_content: str = None, **kwargs) -> str:
    """Render prompt template with variables. Uses fallback_content if DB key is missing."""
    try:
        content = await get_prompt(key)
    except Exception as e:
        if fallback_content is not None:
            logger.warning(f"Using fallback for missing prompt key: {key}")
            content = fallback_content
        else:
            raise

    template = Template(content)
    rendered = template.render(**kwargs)

    # Backward-compat: some stored prompts use {var} instead of Jinja {{ var }}
    # Replace only exact {key} tokens to avoid breaking JSON/normal braces.
    for k, v in kwargs.items():
        token = "{" + str(k) + "}"
        if token in rendered:
            rendered = rendered.replace(token, "" if v is None else str(v))

    return rendered

# Prompt Keys (Constants)
class PromptKeys:
    GIST_IMAGE_SYSTEM = "gist_image_system_prompt"
    STORY_SYSTEM = "new_story_prompt_system"
    HTML_FORMATTER = "html_formatter_system"
    FLUX_BACKGROUND_USER = "flux_background_user_prompt"
    GIST_ENHANCER = "gist_enhancer"
    IMAGE_IDENTITY_LOCK = "image_identity_lock"
    IMAGE_SCENE_DIRECTOR = "image_scene_director"
    GHOST_PERSONALITY = "ghost_personality"
    BOOK_CLASSIFIER = "book_classifier"
    TITLE_GENERATOR = "title_generator_prompt"
    TAGLINE_GENERATOR = "tagline_generator_prompt"
    BACK_BLURB_SYSTEM = "back_blurb_system"
    BACK_VISUAL_SYSTEM = "back_visual_system"
    COVER_SYSTEM_PROMPT = "cover_system_prompt"
    THEME_EXTRACT_PROMPT = "theme_extract_prompt"
    COVER_REQUEST = "cover_request"
    WRITING_STYLE_EXTRACTION = "writing_style_extraction_system"
    ATTIRE_DETECTOR_SYSTEM = "attire_detector_system"
    ATTIRE_DETECTOR_USER = "attire_detector_user"
    TITLE_GENERATOR_SYSTEM = "title_generator_system"
    PROMPT_EDIT_IMAGE_LAYOUT = "prompt_edit_image_layout"
    CONTENT_MODERATION = "content_moderation_prompt"
    STORY_VISUAL_INTELLIGENCE = "story_visual_intelligence_system"


# Function (Constants)
_FUNCTION_CACHE = {}

async def get_functions(key: str) -> str:
    """Get active functions by key with 5-min TTL cache"""
    now = time.time()
    if key in _FUNCTION_CACHE and (now - _FUNCTION_CACHE[key]["timestamp"]) < _CACHE_TTL:
        return _FUNCTION_CACHE[key]["content"]

    doc = await functions_collection.find_one(
        {"key": key, "active": True},
        sort=[("version", -1)]
    )
    if not doc:
        if key in _FUNCTION_CACHE: return _FUNCTION_CACHE[key]["content"]
        raise RuntimeError(f"function not found: {key}")
    
    content = doc["content"]
    _FUNCTION_CACHE[key] = {"content": content, "timestamp": now}
    return content

async def render_functions(key: str, **kwargs) -> str:
    """Render prompt template with variables"""
    content = await get_functions(key)
    # If the stored content is already a dict/list, return it directly.
    if not isinstance(content, str):
        return content

    template = Template(content)
    rendered = template.render(**kwargs)

    rendered_str = rendered.strip()
    if rendered_str.startswith("{") or rendered_str.startswith("["):
        try:
            return json.loads(rendered_str)
        except Exception:
            try:
                parsed = ast.literal_eval(rendered_str)
                if isinstance(parsed, (dict, list)):
                    return parsed
            except Exception:
                pass

    return rendered

class FunctionKeys:
    GENERE_WRITING_STYLE = "writing_styles"
    GENERE_VISUAL_STYLE = "genere_styles"
    COVER_STYLE_PRESETS = "coverStylePresets"
    SUFFIX_MAP = "suffixMap"
    STORY_TONE_STYLES = "tone_map"
    ART_VISUAL_STYLES = "art_styles"
    GENERE_MAPPING = "genre_mapping"
