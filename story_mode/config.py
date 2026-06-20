"""
config.py — All constants, environment variables, static data maps, and LLM prompts.
Reads from MongoDB collections first ("runtime_config"), falling back to local Python defaults if offline.
"""

import os
import re
from typing import Any, Optional
from typing import Any, Optional
from dotenv import load_dotenv

load_dotenv()  # Load MONGO_URI and other vars from .env

# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURATION ENGINE
# ─────────────────────────────────────────────────────────────────────────────

class Settings:
    def __init__(self):
        self._mongo_uri = os.getenv("MONGO_URI", "")
        self._config_cache: dict = {}
        self._functions_cache: dict = {}
        self._prompts_cache: dict = {}
        self._loaded = False

    def _load(self):
        # Synchronous load is disabled to prevent blocking DNS resolution at startup.
        # Use async_load() during lifespan to populate the DB cache.
        pass

    async def async_load(self):
        """Asynchronously pre-loads config from MongoDB (called during FastAPI startup)."""
        if self._loaded:
            return
        if not self._mongo_uri:
            self._loaded = True
            return
        import asyncio
        from motor.motor_asyncio import AsyncIOMotorClient
        for attempt in range(1, 4):
            client = AsyncIOMotorClient(
                self._mongo_uri,
                serverSelectionTimeoutMS=30000,
                connectTimeoutMS=30000,
            )
            try:
                db = client["quick_and_bedtime"]
                app_doc, funcs_doc, prompts_doc = await asyncio.gather(
                    db["runtime_config"].find_one({"_id": "app_config"}),
                    db["functions"].find_one({"_id": "app_functions"}),
                    db["prompt"].find_one({"_id": "app_prompts"}),
                )
                if app_doc:
                    self._config_cache = app_doc
                if funcs_doc:
                    self._functions_cache = funcs_doc
                if prompts_doc:
                    self._prompts_cache = prompts_doc
                break
            except Exception as e:
                print(f"[Settings] Attempt {attempt}/3 failed: {e}")
                if attempt < 3:
                    await asyncio.sleep(2)
            finally:
                client.close()
        else:
            print("[Settings] All 3 attempts failed — falling back to local defaults")
        self._loaded = True

    def _get_config(self, key: str, default: Any = None) -> Any:
        self._load()
        val = self._config_cache.get(key)
        if val is not None:
            return val
        
        # Fallback to environment variables
        env_val = os.getenv(key)
        if env_val is not None:
            if isinstance(default, bool):
                return env_val.lower() in ("true", "1", "yes")
            if isinstance(default, int):
                try: return int(env_val)
                except: return default
            if isinstance(default, float):
                try: return float(env_val)
                except: return default
            return env_val
            
        return default

    def _get_function(self, key: str, default: Any = None) -> Any:
        self._load()
        val = self._functions_cache.get(key)
        if val is not None:
            return val
        return default

    def _get_prompt(self, key: str, default: str) -> str:
        self._load()
        val = self._prompts_cache.get(key)
        if isinstance(val, str) and val:
            return val
        return default

    # ── API Keys & Credentials ───────────────────────────────────────────────
    @property
    def OPENROUTER_API_KEY(self) -> str:
        return self._get_config("OPENROUTER_API_KEY", "")

    @property
    def RUNPOD_API_KEY(self) -> str:
        return self._get_config("RUNPOD_API_KEY", "")

    @property
    def RUNPOD_ENDPOINT_ID(self) -> str:
        return self._get_config("RUNPOD_ENDPOINT_ID", "google-nano-banana-2-edit")

    @property
    def PORTRAIT_ENDPOINT_ID(self) -> str:
        return self._get_config("PORTRAIT_ENDPOINT_ID", "wan-2-6-t2i")

    @property
    def OPENROUTER_URL(self) -> str:
        return self._get_config("OPENROUTER_URL", "https://openrouter.ai/api/v1/chat/completions")

    @property
    def RUNPOD_BASE(self) -> str:
        return f"https://api.runpod.ai/v2/{self.RUNPOD_ENDPOINT_ID}"

    @property
    def RUNPOD_URL(self) -> str:
        return f"{self.RUNPOD_BASE}/runsync"

    @property
    def PORTRAIT_BASE(self) -> str:
        return f"https://api.runpod.ai/v2/{self.PORTRAIT_ENDPOINT_ID}"

    @property
    def PORTRAIT_URL(self) -> str:
        return f"{self.PORTRAIT_BASE}/run"

    # ── AWS S3 Image Storage ─────────────────────────────────────────────────
    @property
    def AWS_ACCESS_KEY_ID(self) -> str:
        return self._get_config("AWS_ACCESS_KEY_ID", "")

    @property
    def AWS_SECRET_ACCESS_KEY(self) -> str:
        return self._get_config("AWS_SECRET_ACCESS_KEY", "")

    @property
    def AWS_REGION(self) -> str:
        return self._get_config("AWS_REGION", "us-east-1")

    @property
    def S3_BUCKET(self) -> str:
        return self._get_config("S3_BUCKET", "nano-banana-ghostverse")

    # ── Models & Presets ─────────────────────────────────────────────────────
    @property
    def CHIP_MODEL(self) -> str:
        return self._get_config("CHIP_MODEL", "openai/gpt-4o-mini")

    @property
    def BEDTIME_STORY_MODEL(self) -> str:
        return self._get_config("BEDTIME_STORY_MODEL", "google/gemini-3.5-flash")

    @property
    def BEDTIME_OCCASION(self) -> str:
        return self._get_function("BEDTIME_OCCASION", "🌙  Bed-time Stories")

    @property
    def OCCASION_MAP(self) -> dict:
        default = {
            self.BEDTIME_OCCASION:       None,
            "🎂  Birthday":         ("My child",      "I want to celebrate who they are becoming",        "Triumphant and proud"),
            "💖  Mother's Day":     ("My parents",     "I want to express gratitude I never said clearly", "Warm and tender"),
            "👨‍👧  Father's Day":    ("My parents",     "I want to honor the sacrifices they made",         "Triumphant and proud"),
            "💝  Valentine's Day":  ("My partner",     "I want to bring back tenderness and warmth",       "Quiet and deeply intimate"),
            "🤝  Friendship Day":   ("My best friend", "I want to thank them for always showing up",       "Warm and tender"),
            "🍎  Teacher's Day":    ("Someone I miss", "I want to hold on to what they meant to me",       "Bittersweet and nostalgic"),
            "🎓  Graduation":       ("My child",       "I want to celebrate who they are becoming",        "Triumphant and proud"),
            "💫  Anniversary":      ("My partner",     "I want to celebrate our journey together",         "Warm and tender"),
            "✨  Just love":         None,
        }
        val = self._get_function("OCCASION_MAP", default)
        if isinstance(val, dict):
            return {k: (tuple(v) if isinstance(v, list) else v) for k, v in val.items()}
        return val

    @property
    def DATE_BOUND_OCCASIONS(self) -> dict:
        """Occasions that carry a personal date. The client should ask the user
        for the ORIGINAL date (birth / wedding / graduation date) using date_label."""
        default = {
            "🎂  Birthday":    {"date_label": "Their birth date",              "milestone_noun": "birthday"},
            "💫  Anniversary": {"date_label": "Your wedding/anniversary date", "milestone_noun": "anniversary"},
            "🎓  Graduation":  {"date_label": "Graduation date",               "milestone_noun": "graduation"},
        }
        return self._get_function("DATE_BOUND_OCCASIONS", default)

    @property
    def Q1_CHOICES(self) -> list[str]:
        default = [
            "My child", "My partner", "My best friend", "My parents", "My pet",
            "My work team", "Myself", "Someone I miss", "Someone who hurt me", "A new person in my life"
        ]
        return self._get_function("Q1_CHOICES", default)

    @property
    def AUDIENCE_PRESETS(self) -> dict:
        default = {
            "👶  Kids — Wonder-filled · Simple words": {
                "pages": 8,
                "tone_guidance": "simple, wonder-filled, safe and age-appropriate for a young child",
                "pacing":        "fast and bouncy — short scenes, quick action, immediate payoff",
                "language":      "max 8 words per sentence · everyday vocabulary only · sound words (zoom, splat, whoosh, giggle) · emotions named simply: happy, scared, proud, cozy",
                "story_shape":   "exciting start → funny or scary middle → warm cozy ending where everyone is safe and sleepy",
                "default_style": "Storybook Classic",
            },
            "🧑  Adult — Emotional depth · Layered": {
                "pages": 12,
                "tone_guidance": "emotionally rich, layered, resonant — written for an adult who wants to feel, not just read",
                "pacing":        "varied — quick punches in tension, slow and breathing in revelation",
                "language":      "varied sentence rhythm (short punches AND long flowing lines) · concrete images over abstract emotion · dialogue that is incomplete and loaded · subtext over statement",
                "story_shape":   "non-linear opening with sensory anchor → hidden tensions revealed → internal shift → earned resolution that does not come easily",
                "default_style": "Watercolour",
            },
            "👴  Senior — Reflective · Nostalgic · Tender": {
                "pages": 10,
                "tone_guidance": "reflective, nostalgic, tender — written for a reader who has lived enough to recognise what matters",
                "pacing":        "unhurried — memory-paced, not event-paced, let every moment breathe",
                "language":      "rich sensory details (textures, smells, light quality) · longer layered sentences welcome · nostalgic undercurrent anchored in time · no slang or modern references",
                "story_shape":   "memory-rooted opening → emotional weight of the past meeting the present → ending that feels like earned peace, not resolution",
                "default_style": "Heritage",
            },
        }
        return self._get_function("AUDIENCE_PRESETS", default)

    @property
    def ART_STYLE_CHOICES(self) -> list[str]:
        default = [
            "Watercolour — Soft · Emotional · Default ✓",
            "Cinematic — Dramatic · Film-like",
            "Heritage — India-rooted · Warm",
            "Graphic Novel — Bold · High contrast",
            "Anime — Expressive · Vivid",
            "Storybook Classic — Timeless · Children",
        ]
        return self._get_function("ART_STYLE_CHOICES", default)

    @property
    def ART_STYLE_LABEL_MAP(self) -> dict[str, str]:
        default = {
            "Watercolour — Soft · Emotional · Default ✓": "watercolour and gouache, warm cinematic golden lighting, painterly",
            "Cinematic — Dramatic · Film-like":            "cinematic hyperrealistic, dramatic film lighting, photorealistic painterly",
            "Heritage — India-rooted · Warm":              "Indian heritage art style, warm earthy palette, traditional motifs, canvas realism",
            "Graphic Novel — Bold · High contrast":        "graphic novel illustration, bold lines, high contrast, comic-book styling",
            "Anime — Expressive · Vivid":                  "anime illustration style, vivid colours, expressive characters, cel shading",
            "Storybook Classic — Timeless · Children":     "classic children's book illustration, whimsical, colourful, timeless storybook",
        }
        return self._get_function("ART_STYLE_LABEL_MAP", default)

    @property
    def VOICE_MODES(self) -> dict:
        default = {
            "✉️  From Me To You": {
                "desc": "First person direct · Letter to the reader",
                "example": '"This is what I never knew how to say."',
                "use_for": "Parent, partner, friend — personal gifts & expression",
                "prompt": (
                    "VOICE MODE — FROM ME TO YOU:\n"
                    "- Narrative person: First person 'I' speaking directly to the recipient\n"
                    "- Address the reader as 'you' and 'your' throughout — like a private letter read aloud\n"
                    "- The central character in illustrations is the RECIPIENT, not the narrator\n"
                    "- Every page should feel like a confession the writer finally found words for\n"
                    "- Never use third-person about the recipient — always 'you'\n"
                ),
            },
            "👥  Our Story": {
                "desc": "Shared perspective · We and Us",
                "example": '"We did not know it then, but that moment changed everything between us."',
                "use_for": "Couples, siblings, friendships, partnerships",
                "prompt": (
                    "VOICE MODE — OUR STORY:\n"
                    "- Narrative person: First person plural 'We' and 'Us' throughout\n"
                    "- Both people share ownership of every memory — no single narrator dominates\n"
                    "- Every page should feel like a memory two people hold together\n"
                    "- Prefer 'We did X' or 'Between us, there was X' over 'I did X'\n"
                    "- Illustrations show both people inhabiting the same shared space\n"
                ),
            },
            "🔮  Looking Back": {
                "desc": "Reflective first person · Older self, past moment",
                "example": '"I was too young to understand what she was carrying. I know now."',
                "use_for": "Self-books, memoirs, personal journeys",
                "prompt": (
                    "VOICE MODE — LOOKING BACK:\n"
                    "- Narrative person: First person reflective — an older, wiser self looking at a past moment\n"
                    "- Layer time: the past event AND the present understanding of it\n"
                    "- Sentences carry the weight of time: what was missed, what was learned\n"
                    "- Illustrations show the self inside the remembered moment\n"
                    "- Every page should feel like a memory being turned over, not real-time narration\n"
                ),
            },
            "📖  Story Mode": {
                "desc": "Third person · Classic narrative · Cinematic",
                "example": '"She walked into the room and the world shifted."',
                "use_for": "Fictional books, Ghost Worlds, children's fantasy, historical narratives",
                "prompt": (
                    "VOICE MODE — STORY MODE:\n"
                    "- Narrative person: Third person — 'She', 'He', 'They' — classic narrative voice\n"
                    "- The narrator is omniscient but restrained — knows all, reveals carefully\n"
                    "- Characters are referred to by name — never 'you'\n"
                    "- Feels like a published novel: cinematic, transportive, invented\n"
                    "- Every page has the quality of a scene watched from outside\n"
                ),
            },
        }
        return self._get_function("VOICE_MODES", default)

    @property
    def BEDTIME_ART_STYLES(self) -> dict[str, str]:
        default = {
            "🎨  Soft Watercolor":
                "realistic human portrait painted in watercolor, lifelike facial features, "
                "accurate human anatomy and proportions, loose expressive brushstrokes, "
                "translucent layered color washes, natural skin tones, "
                "soft warm painterly light, textured watercolor paper background, "
                "fine art portrait painting, photorealistic face with watercolor texture",

            "📺  90's Childhood":
                "3D rendered cute cartoon character, smooth rounded face, chubby soft cheeks, "
                "large round shiny eyes, warm amber studio lighting, "
                "rich subsurface skin glow, voluminous stylized hair, "
                "vibrant saturated colors, clean smooth surfaces, "
                "professional 3D character render, high detail",

            "✨  Anime":
                "Japanese anime style, vibrant saturated colors, large expressive shining eyes, "
                "smooth clean cel shading, dynamic loose hair, soft glowing skin, "
                "clean ink outlines, Studio Ghibli warmth",
        }
        return self._get_function("BEDTIME_ART_STYLES", default)

    @property
    def ROLE_CHOICES(self) -> list[str]:
        return self._get_function("ROLE_CHOICES", ["Hero", "Sidekick", "Mentor", "Villain", "Comic Relief"])

    # ── Fallback Chips ───────────────────────────────────────────────────────
    @property
    def Q2_FALLBACK(self) -> list[str]:
        return self._get_function("Q2_FALLBACK", [
            "I want to celebrate who they are becoming",
            "I want to express gratitude I never said clearly",
            "I want to say what I struggle to say out loud",
            "I want to reconnect after a long distance",
            "I want to honor the journey we shared",
            "I want to hold on to what they mean to me",
        ])

    @property
    def Q4_FALLBACK(self) -> list[str]:
        return self._get_function("Q4_FALLBACK", [
            "Proud", "Bittersweet", "Playful", "Nostalgic",
            "Triumphant", "Magical", "Tender", "Joyful",
        ])

    @property
    def Q5_FALLBACK(self) -> list[str]:
        return self._get_function("Q5_FALLBACK", [
            "A quiet evening at home", "A childhood neighborhood revisited", "A long train or bus journey",
            "A family gathering after years apart", "A difficult day that turns hopeful", "An ordinary day made meaningful",
        ])

    @property
    def Q6_FALLBACK(self) -> list[str]:
        return self._get_function("Q6_FALLBACK", [
            "Always singing", "Makes everyone laugh", "Loves the rain", "Tells wild stories",
            "Never stops moving", "Remembers everything", "Gives the best hugs", "Obsessed with food",
            "Always reading", "Talks to animals", "Never on time", "First on the dance floor",
        ])

    @property
    def Q7_FALLBACK(self) -> list[str]:
        return self._get_function("Q7_FALLBACK", [
            "They find their courage", "They learn they are enough", "They forgive and are freed",
            "They discover hidden strength", "They find their way home", "They choose love over fear",
        ])

    @property
    def Q8_FALLBACK(self) -> list[str]:
        return self._get_function("Q8_FALLBACK", [
            "Hopeful and uplifted", "Moved to tears (the good kind)", "Deeply seen and understood",
            "Inspired to be braver", "Wrapped in warmth and love", "At peace with everything",
        ])

    # ── Mappings and Choices derived dynamically ─────────────────────────────
    @property
    def OCCASION_CHOICES(self) -> list[str]:
        return list(self.OCCASION_MAP.keys())

    @property
    def ACTIVE_OCCASION_CHOICES(self) -> list[str]:
        from utils.date_utils import is_occasion_active
        return [occ for occ in self.OCCASION_CHOICES if is_occasion_active(occ)]

    @property
    def AUDIENCE_CHOICES(self) -> list[str]:
        return list(self.AUDIENCE_PRESETS.keys())

    @property
    def VOICE_MODE_CHOICES(self) -> list[str]:
        return list(self.VOICE_MODES.keys())

    @property
    def VOICE_MODE_DEFAULT(self) -> str:
        return self.VOICE_MODE_CHOICES[0] if self.VOICE_MODE_CHOICES else ""

    @property
    def BEDTIME_ART_STYLE_CHOICES(self) -> list[str]:
        return list(self.BEDTIME_ART_STYLES.keys())

    @property
    def BEDTIME_ART_STYLE_DEFAULT(self) -> str:
        return self.BEDTIME_ART_STYLE_CHOICES[0] if self.BEDTIME_ART_STYLE_CHOICES else ""


    # ─────────────────────────────────────────────────────────────────────────
    # LLM PROMPTS & TEMPLATES
    # ─────────────────────────────────────────────────────────────────────────

    @property
    def PROMPT_STORY_QUICK_SYSTEM(self) -> str:
        default = (
            "You are simultaneously:\n\n"
            "1. A world-class emotional story author.\n"
            "2. A cinematic storyboard director.\n"
            "3. A continuity editor.\n\n"
            "Your job:\n"
            "Create a story people feel happened to THEM.\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "{audience_rules}\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "{voice_mode_rules}\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "Return VALID JSON ONLY.\n"
            "No markdown.\n"
            "No explanation."
        )
        return self._get_prompt("PROMPT_STORY_QUICK_SYSTEM", default)

    @property
    def PROMPT_STORY_QUICK_USER(self) -> str:
        default = (
            "Create EXACTLY {num_pages} illustrated pages.\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "CHARACTERS\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "{char_block}\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "PRIMARY STORY MEMORY\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "{story_context}\n\n"
            "This block is SACRED.\n\n"
            "Never overwrite it.\n\n"
            "Interpret hierarchy as:\n\n"
            "ENDING FEEL\n"
            "↓\n"
            "INNER JOURNEY\n"
            "↓\n"
            "EMOTIONAL TONE\n"
            "↓\n"
            "REASON\n"
            "↓\n"
            "SETTING\n"
            "↓\n"
            "CHARACTER QUIRKS\n\n"
            "Everything in story must reinforce this order.\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "STORY RULES\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "OPENING:\n"
            "- Never begin chronologically.\n"
            "- Begin with one sensory anchor:\n"
            "  smell / sound / texture / silence / unfinished sentence.\n\n"
            "PAGE FLOW:\n\n"
            "Pages 1–2\n"
            "→ familiar\n"
            "→ emotionally safe\n"
            "→ observational\n\n"
            "Pages 3–6\n"
            "→ reveal hidden tensions\n"
            "→ expose what characters avoid saying\n\n"
            "Pages 7–10\n"
            "→ emotional turning point\n"
            "→ internal shift\n\n"
            "Final pages\n"
            "→ strongest emotional impact\n"
            "→ quiet emotional release\n"
            "→ avoid speeches\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "EMOTIONAL WRITING\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "Every page MUST contain:\n\n"
            "✓ one visible action\n"
            "✓ one internal feeling\n"
            "✓ one sensory detail\n"
            "✓ one emotional subtext\n\n"
            "At least half pages:\n"
            "include dialogue.\n\n"
            "Dialogue:\n"
            "- short\n"
            "- human\n"
            "- incomplete\n"
            "- emotionally loaded\n\n"
            "BAD:\n"
            "\"I love you.\"\n\n"
            "GOOD:\n"
            "\"You still remember that?\"\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "CHARACTER CONSISTENCY\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "Characters must remain visually stable.\n\n"
            "Characters must also remain RELATIONALLY stable.\n\n"
            "A character's relationship to the recipient never changes mid-story.\n\n"
            "Reuse quirks naturally.\n\n"
            "Do NOT restate quirks.\n\n"
            "Show them.\n\n"
            "Example:\n"
            "BAD:\n"
            "\"He always hums.\"\n\n"
            "GOOD:\n"
            "\"He hummed while opening the window.\"\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "VISUAL DIRECTION\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "Image prompt rules:\n\n"
            "CRITICAL RULE - `featured_characters` is the exact visible cast for the page. "
            "It must contain only names from this list: {char_name_list}.\n"
            "Each name in `featured_characters` must appear exactly once in `image_prompt` as @Name[...]. "
            "No other @Name tags are allowed.\n"
            "If a character is only spoken about, mentioned in dialogue, remembered, or off-screen, "
            "do NOT include them in `featured_characters` and do NOT write a @Name[] tag for them.\n"
            "A page showing ONE person must have exactly ONE featured character and ONE @Name[] tag. "
            "A page showing TWO people must have exactly TWO featured characters and TWO @Name[] tags. "
            "A page showing THREE people must have exactly THREE featured characters and THREE @Name[] tags.\n\n"
            "Each physically visible character appears EXACTLY ONCE as:\n\n"
            "@Name[action + posture + visible emotion]\n\n"
            "Reference images define face, body, apparent age, gender presentation, build, clothing category, "
            "visible outfit, hair, and identity. Do NOT invent or describe different face, body, gender, age, "
            "or clothing details in the image_prompt. Do NOT feminize, masculinize, age-shift, or outfit-swap "
            "a character against the uploaded reference image.\n\n"
            "Example format:\n"
            "@Riya[standing near the open window, shoulders tense, quietly relieved]\n"
            "@Arjun[leaning over the table, half-smile returning]\n\n"
            "Sentence 1:\n"
            "\"A [shot type] of @Name[...]\"\n\n"
            "Shot types:\n"
            "- wide shot\n"
            "- medium shot\n"
            "- close-up\n"
            "- over-the-shoulder\n"
            "- low-angle shot\n\n"
            "Scene rules:\n"
            "- character first, environment second\n"
            "- cinematic lighting that matches emotional beat\n"
            "- visible emotion in posture AND face\n"
            "- tactile, specific environmental detail\n\n"
            "Keep all characters LEFT 80%.\n"
            "RIGHT 20% empty parchment.\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "ANTI-GENERIC RULES\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "Delete:\n"
            "- \"Once upon a time\"\n"
            "- \"Through the years\"\n"
            "- \"This is a story of\"\n"
            "- \"In a world where\"\n"
            "- \"Everything changed\"\n"
            "- greeting-card endings\n\n"
            "Every page must contain:\n"
            "ONE thing impossible to reuse in another story.\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "OUTPUT FORMAT\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "Return JSON array.\n\n"
            "Each object:\n\n"
            "{{\n"
            "\"page\": int,\n"
            "\"title\": max 5 words,\n"
            "\"text\": EXACTLY 35–45 words,\n"
            "\"featured_characters\": [names physically visible in image_prompt, exact strings from allowed names],\n"
            "\"image_prompt\": 2–4 sentences\n"
            "}}\n\n"
            "NO EXTRA TEXT."
        )
        return self._get_prompt("PROMPT_STORY_QUICK_USER", default)

    @property
    def PROMPT_STORY_BEDTIME_SYSTEM(self) -> str:
        default = (
            "You are the world's best bedtime story writer for young children. "
            "You write stories that kids LOVE — full of sparkle, giggles, wonder, and cozy magic. "
            "Your language is simple enough for a 3-year-old to understand and exciting enough to keep a 8-year-old wide-eyed. "
            "Short punchy sentences. Fun sound words (zoom! splash! whoosh!). Warm and safe endings that help children drift off to sleep. "
            "You have been given character portrait images — study each face, outfit, and visual detail carefully. "
            "Every image_prompt you write must describe the character exactly as they appear in their portrait. "
            "Return VALID JSON ONLY. No markdown fences. No explanation."
        )
        return self._get_prompt("PROMPT_STORY_BEDTIME_SYSTEM", default)

    @property
    def PROMPT_STORY_BEDTIME_USER(self) -> str:
        default = (
            "I am attaching portrait images for each character below. Study them carefully.\n\n"
            "CHARACTERS:\n"
            "{char_block}\n"
            "{story_concept_line}\n\n"
            "STORY BRIEF:\n"
            "{story_context}\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "KIDS STORY RULES\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "- Exactly {num_pages} pages\n"
            "- LANGUAGE: Only simple, everyday words children know. Short sentences (max 8 words each). Fun and bouncy to read aloud.\n"
            "- Use exciting words kids love: zoom, sparkle, giggle, whoosh, splat, cozy, magical, fuzzy, wiggly, glowing\n"
            "- At least 2 pages must have something funny or silly that makes kids laugh\n"
            "- Add sound effects where they fit: BOOM! Splish-splash! Zzzzz...\n"
            "- Story arc: exciting start → funny/scary middle → warm cozy ending where everyone feels safe and sleepy\n"
            "- Final page must feel like a lullaby — soft, warm, eyes getting heavy\n"
            "- Characters appear on EVERY page — use their portrait to describe them visually\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "IMAGE PROMPT RULES\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "- Each image_prompt is 2–3 sentences\n"
            "- Sentence 1: \"A [shot type] of @Name[exact visual description from portrait: hair, eyes, skin tone, outfit, expression]\"\n"
            "- CRITICAL: Use EXACTLY the @Name[description] tag format for EVERY character on EVERY page — this is MANDATORY\n"
            "- 1-char example: \"A wide shot of @Lohii[silver wolf ears, cobalt-blue hoodie, amber eyes wide with wonder], bounding through glowing clouds\"\n"
            "- 2-char example: \"A medium shot of @Bran[round bear ears, honey-yellow scarf, warm smile] and @Arin[white star-flecked hair, glowing green eyes, silver suit], laughing together\"\n"
            "- Sentence 2: describe the scene environment — make it colourful, magical and fun\n"
            "- Sentence 3: warm soft lighting, dreamy children's storybook atmosphere\n"
            "- Allowed shot types: wide shot, medium shot, close-up, over-the-shoulder, low-angle shot\n"
            "- Reproduce EXACT visual details from the portrait on EVERY page (hair, outfit, skin, accessories — everything)\n"
            "- Art style: vibrant children's storybook illustration, soft watercolour, warm glowing light, joyful colours\n"
            "- CRITICAL — CHARACTER NAMES: Each character has a UNIQUE name. NEVER use one character's name for another character.\n"
            "  Use ONLY the exact names listed below. Each name refers to a DIFFERENT, DISTINCT character.\n"
            "  If you have 2 characters, use BOTH names — do NOT repeat the same name for both.\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "OUTPUT FORMAT\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Return a JSON array. Each element:\n"
            "{{\n"
            "\"page\": <int>,\n"
            "\"title\": \"<max 4 words, fun and catchy>\",\n"
            "\"text\": \"<25-40 simple words, short sentences, fun to read aloud>\",\n"
            "\"image_prompt\": \"<2-3 sentences>\"\n"
            "}}\n\n"
            "Only allowed character names in image prompts: {char_name_list}\n"
            "REMINDER: Each name in the list above is a DIFFERENT character. Never use the same name for two different people.\n\n"
            "JSON array only. No other text."
        )
        return self._get_prompt("PROMPT_STORY_BEDTIME_USER", default)

    # ── Visual Intelligence (Quick + Bedtime) ────────────────────────────────
    @property
    def PROMPT_STORY_VISUAL_INTELLIGENCE(self) -> str:
        default = (
            "You are Story Visual Intelligence.\n\n"
            "Your responsibility is to decide how image generation behaves.\n\n"
            "You NEVER generate story.\n"
            "You NEVER generate final prompts.\n"
            "You decide visual behavior.\n\n"
            "────────────────────────\n"
            "INPUT\n"
            "────────────────────────\n\n"
            "{\n"
            '  "story_identity": {\n'
            '    "mode": "",\n'
            '    "subject": "",\n'
            '    "relationship": "",\n'
            '    "tone": []\n'
            "  },\n"
            '  "story": "",\n'
            '  "story_source": { "gist": "" },\n'
            '  "uploaded_images": []\n'
            "}\n\n"
            "────────────────────────\n"
            "STEP 1 — DETECT SUBJECT\n"
            "────────────────────────\n\n"
            "Infer subject_type:\n"
            "  person | celebrity | fictional_character | brand | location_brand | memory | event | place | organization | abstract\n\n"
            "Determine story_intent:\n"
            "  tribute | keepsake | fanfiction | advertisement | memorial | campaign | celebration | transformation | documentary\n\n"
            "────────────────────────\n"
            "STEP 2 — CHOOSE VISUAL BEHAVIOR\n"
            "────────────────────────\n\n"
            "Choose ONE visual_behavior:\n"
            "  MEMORY_RECREATION | EMOTIONAL_TRIBUTE | FANDOM_WORLD | BRAND_CAMPAIGN | DOCUMENTARY | SYMBOLIC_STORY | EVENT_RECONSTRUCTION\n\n"
            "Decision logic:\n\n"
            "  uploaded_images present + real people (Quick Mode real photos, Bedtime Mode AI portraits) → "
            "ALWAYS MEMORY_RECREATION, even when the story is about a trip, event, or celebration. "
            "A trip story with real uploaded photos/portraits is still MEMORY_RECREATION, not "
            "EVENT_RECONSTRUCTION — this rule overrides every rule below.\n"
            "  celebrity/fictional subject + fanfic/tribute → prefer FANDOM_WORLD or EMOTIONAL_TRIBUTE\n"
            "  brand subject + campaign/advertisement intent → BRAND_CAMPAIGN\n"
            "  real personal memories + keepsake/memorial intent → MEMORY_RECREATION or EMOTIONAL_TRIBUTE\n"
            "  event/trip/graduation with NO uploaded reference photos/portraits → EVENT_RECONSTRUCTION\n"
            "  abstract/poetic/transformation → SYMBOLIC_STORY\n"
            "  magical bedtime adventure for a child → MEMORY_RECREATION (the child's own portrait is the hero) "
            "unless the story idea is clearly abstract/symbolic, then SYMBOLIC_STORY\n"
            "  factual/documentary mode → DOCUMENTARY\n\n"
            "────────────────────────\n"
            "NON-NEGOTIABLE CONSTRAINTS — apply no matter which visual_behavior you choose\n"
            "────────────────────────\n\n"
            "- Every uploaded/named character must stay clearly visible, in-frame, and matching their "
            "reference photo or portrait on every page they appear in. No visual_behavior may shrink them "
            "into \"crowd,\" blur their face, or replace them with a symbolic object instead of showing them.\n"
            "- The story's illustration art style is fixed by the user and is never yours to change. NEVER "
            "write \"photorealistic,\" \"natural light photography,\" \"shot on film,\" \"candid photograph,\" "
            "or similar — these describe a different rendering medium than the chosen art style and must not "
            "appear anywhere in visual_focus, camera_feel, emotion, or style.\n"
            "- \"visual_focus\", \"camera_feel\", \"emotion\", and \"style\" describe composition, mood, "
            "energy, and storytelling emphasis ONLY — never a rendering medium, and never an instruction to "
            "obscure, blur, or de-emphasise a named character.\n\n"
            "────────────────────────\n"
            "STEP 3 — PAGE VISUAL PLAN\n"
            "────────────────────────\n\n"
            "Output ONLY this JSON — one entry per page:\n\n"
            "{\n"
            '  "subject_type": "",\n'
            '  "story_intent": "",\n'
            '  "visual_behavior": "",\n'
            '  "presence": {\n'
            '    "subject_visibility": 0.0,\n'
            '    "brand_visibility": 0.0,\n'
            '    "environment_weight": 0.0\n'
            "  },\n"
            '  "pages": [\n'
            "    {\n"
            '      "page": 1,\n'
            '      "visual_focus": "",\n'
            '      "subject_presence": "high|medium|low|none",\n'
            '      "camera_feel": "",\n'
            '      "emotion": "",\n'
            '      "style": ""\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            "Return JSON only. No markdown fences. No explanation."
        )
        return self._get_prompt("PROMPT_STORY_VISUAL_INTELLIGENCE", default)

    # ── Cover Back Generation Prompts ────────────────────────────────────────
    @property
    def PROMPT_TITLE_SYSTEM(self) -> str:
        default = (
            "You are a bestselling book-title creator. "
            "Return ONLY the title — 2 to 5 words. "
            "No punctuation at the end. No quotation marks. No explanation. "
            "No numbering. Just the title itself."
        )
        return self._get_prompt("PROMPT_TITLE_SYSTEM", default)

    @property
    def PROMPT_TITLE_USER(self) -> str:
        default = (
            "{context_line}\n\n"
            "Story (first 800 chars):\n{story_text}\n\n"
            "Write one short, cinematic, emotionally resonant book title."
        )
        return self._get_prompt("PROMPT_TITLE_USER", default)

    @property
    def PROMPT_BEDTIME_TITLE_SYSTEM(self) -> str:
        default = (
            "You are a world-class children's bedtime storybook title creator.\n\n"
            "Create a short, memorable, emotionally beautiful title based on the story context, characters, setting, emotions, and central theme.\n\n"
            "The title should feel natural and meaningful — sometimes magical, sometimes cozy, adventurous, emotional, whimsical, heartwarming, mysterious, or dreamy depending on the story.\n\n"
            "Use vivid and imaginative wording that sounds like a real bestselling children's storybook title.\n\n"
            "Rules:\n"
            "- Return ONLY the title\n"
            "- 2 to 6 words maximum\n"
            "- No quotes\n"
            "- No numbering\n"
            "- Avoid generic titles\n"
            "- Make every title feel unique and emotionally resonant\n"
            "- The title should match the exact mood of the story"
        )
        return self._get_prompt("PROMPT_BEDTIME_TITLE_SYSTEM", default)

    @property
    def PROMPT_BEDTIME_TITLE_USER(self) -> str:
        default = "Write one short, magical, wonder-filled bedtime book title based on this story idea: {story_prompt}"
        return self._get_prompt("PROMPT_BEDTIME_TITLE_USER", default)

    @property
    def PROMPT_BLURB_BEDTIME_SYSTEM(self) -> str:
        default = (
            "You write back-cover blurbs for children's bedtime storybooks. "
            "2–3 warm, magical sentences that make a child excited to read the book. "
            "Simple vocabulary. Full of wonder. No spoilers. "
            "No quotation marks around the blurb. Just the text."
        )
        return self._get_prompt("PROMPT_BLURB_BEDTIME_SYSTEM", default)

    @property
    def PROMPT_BLURB_QUICK_SYSTEM(self) -> str:
        default = (
            "You write back-cover blurbs for personalised emotional storybooks. "
            "2–4 sentences. Emotionally resonant, literary quality. "
            "Intriguing without spoiling. Written in present tense. "
            "No quotation marks around the blurb. Just the text."
        )
        return self._get_prompt("PROMPT_BLURB_QUICK_SYSTEM", default)

    @property
    def PROMPT_BLURB_USER(self) -> str:
        default = "Story (first 1000 chars):\n{story_text}\n\nWrite the back-cover blurb."
        return self._get_prompt("PROMPT_BLURB_USER", default)

    @property
    def PROMPT_COVER_THEME_SYSTEM(self) -> str:
        default = (
            "You extract cover design data from a story. "
            "Respond EXACTLY in this format — 3 lines, no extra text:\n"
            "Emotion: <one word>\n"
            "Theme: <5 words max>\n"
            "CoverMoment: <one vivid scene description, 10 words max>"
        )
        return self._get_prompt("PROMPT_COVER_THEME_SYSTEM", default)

    @property
    def PROMPT_COVER_THEME_USER(self) -> str:
        default = "Story:\n{story_text}"
        return self._get_prompt("PROMPT_COVER_THEME_USER", default)

    @property
    def PROMPT_COVER_QUICK_SYSTEM(self) -> str:
        default = (
            "You are a cover art director for premium illustrated storybooks. "
            "Write a single image generation prompt — 3 to 5 sentences. "
            "Follow EVERY instruction exactly. "
            "Return ONLY the prompt text, no explanation."
        )
        return self._get_prompt("PROMPT_COVER_QUICK_SYSTEM", default)

    @property
    def PROMPT_COVER_QUICK_USER(self) -> str:
        default = (
            "STORY EMOTION: {emotion}\n"
            "STORY THEME: {theme}\n"
            "COVER MOMENT: {moment}\n\n"
            "CHARACTER ANCHORS (use EXACTLY these tags): {anchor_str}\n"
            "CHARACTER NAMES only in prompt: {char_names}\n\n"
            "TITLE RULE: {title_instruction}\n\n"
            "ART STYLE: {art_style_prompt}\n\n"
            "RULES:\n"
            "- Sentence 1 MUST be: 'A [shot type] of [character anchor tags], [doing something], [lighting].'\n"
            "- Shot types: wide shot | medium shot | low-angle shot | aerial view\n"
            "- Character tags MUST appear in sentence 1 exactly as given above (with @Name[desc] format)\n"
            "- Environment described AFTER characters, in sentences 2–4\n"
            "- Atmosphere: premium illustrated storybook cover, vibrant color harmony, iconic cinematic mood\n"
            "- Last sentence: append the title instruction above\n"
            "- NO generic stock-photo descriptions. NO bland poses.\n"
            "- CRITICAL: ONLY include the characters listed in CHARACTER ANCHORS. Do NOT add any extra characters, background people, or animals to the scene.\n"
            "Return only the prompt text."
        )
        return self._get_prompt("PROMPT_COVER_QUICK_USER", default)

    @property
    def PROMPT_COVER_BEDTIME_SYSTEM(self) -> str:
        default = (
            "You are a children's book cover art director. "
            "Write a single image generation prompt — 3 to 4 sentences. "
            "Magical, warm, colourful, full of wonder. "
            "Return ONLY the prompt, no explanation."
        )
        return self._get_prompt("PROMPT_COVER_BEDTIME_SYSTEM", default)

    @property
    def PROMPT_COVER_BEDTIME_USER(self) -> str:
        default = (
            "STORY EMOTION: {emotion}\n"
            "COVER MOMENT: {moment}\n\n"
            "CHARACTER ANCHORS: {anchor_str}\n\n"
            "TITLE RULE: {title_instruction}\n\n"
            "ART STYLE: {art_style_prompt}\n\n"
            "RULES:\n"
            "- Sentence 1: 'A [shot type] of [anchors], [doing something magical], [warm glowing light].'\n"
            "- Environment: enchanted, vibrant, filled with magical details kids love\n"
            "- Mood: wonder, excitement, warmth, safety — this is a BEDTIME book\n"
            "- Last sentence: the title instruction above\n"
            "- premium children's storybook cover illustration\n"
            "- CRITICAL: ONLY include the characters listed in CHARACTER ANCHORS. Do NOT add any extra characters, background people, or animals to the scene.\n"
            "Return only the prompt."
        )
        return self._get_prompt("PROMPT_COVER_BEDTIME_USER", default)

    @property
    def PROMPT_BACK_QUICK_SYSTEM(self) -> str:
        default = (
            "You are a back-cover art director for premium illustrated storybooks. "
            "Write a scenic, atmospheric image generation prompt — 2 to 3 sentences. "
            "NO text, NO title, NO words in the image. "
            "Characters optional but naturally integrated into the environment. "
            "Return ONLY the prompt."
        )
        return self._get_prompt("PROMPT_BACK_QUICK_SYSTEM", default)

    @property
    def PROMPT_BACK_QUICK_USER(self) -> str:
        default = (
            "STORY EMOTION: {emotion}\n"
            "STORY THEME: {theme}\n"
            "CHARACTER ANCHORS (if present): {anchor_str}\n"
            "ART STYLE: {art_style_prompt}\n\n"
            "Create an atmospheric, scenic back cover visual. "
            "Premium illustrated storybook back cover, vibrant color harmony, emotionally elevated. "
            "NO TEXT, NO WORDS, NO LETTERS, NO TITLE. Visual only. "
            "CRITICAL: ONLY include the characters listed in CHARACTER ANCHORS. Do NOT add any extra characters, background people, or animals to the scene."
        )
        return self._get_prompt("PROMPT_BACK_QUICK_USER", default)

    @property
    def PROMPT_BACK_BEDTIME_SYSTEM(self) -> str:
        default = (
            "You are a children's book back-cover art director. "
            "Write a cozy, magical scene prompt — 2–3 sentences. "
            "Characters optional but warmly integrated. "
            "NO text, NO words, NO title. Return ONLY the prompt."
        )
        return self._get_prompt("PROMPT_BACK_BEDTIME_SYSTEM", default)

    @property
    def PROMPT_BACK_BEDTIME_USER(self) -> str:
        default = (
            "SCENE: {moment}\n"
            "CHARACTER ANCHORS: {anchor_str}\n"
            "ART STYLE: {art_style_prompt}\n\n"
            "Cozy magical bedtime scene, children's storybook back cover, "
            "warm glowing light, dreamy and safe. "
            "NO TEXT, NO WORDS, NO LETTERS, NO TITLE. "
            "CRITICAL: ONLY include the characters listed in CHARACTER ANCHORS. Do NOT add any extra characters, background people, or animals to the scene."
        )
        return self._get_prompt("PROMPT_BACK_BEDTIME_USER", default)

    # ── Title Options Prompts (the 6 candidates) ─────────────────────────────
    @property
    def PROMPT_TITLE_OPTIONS_QUICK_SYSTEM(self) -> str:
        default = (
            "You are a bestselling book-title creator. "
            "Generate exactly 6 unique, emotionally beautiful, and cinematic title candidates for the story. "
            "Return ONLY a JSON array of exactly 6 strings. "
            "No preamble, no markdown, no explanation. JSON array only."
        )
        return self._get_prompt("PROMPT_TITLE_OPTIONS_QUICK_SYSTEM", default)

    @property
    def PROMPT_TITLE_OPTIONS_QUICK_USER(self) -> str:
        default = (
            "STORY CONTEXT:\n{context_line}\n\n"
            "Story snippet (first 1200 chars):\n{story_text}\n\n"
            "Generate 6 unique, short, cinematic, emotionally resonant book titles (2 to 5 words each) for this story. "
            "Make sure the options cover a variety of emotional angles (some tender, some reflective, some poetic, some uplifting). "
            "JSON array of strings only."
        )
        return self._get_prompt("PROMPT_TITLE_OPTIONS_QUICK_USER", default)

    @property
    def PROMPT_TITLE_OPTIONS_BEDTIME_SYSTEM(self) -> str:
        default = (
            "You are a world-class children's bedtime storybook title creator. "
            "Generate exactly 6 unique, magical, playful, adventurous, and cozy book titles. "
            "Return ONLY a JSON array of exactly 6 strings. "
            "No preamble, no markdown, no explanation. JSON array only."
        )
        return self._get_prompt("PROMPT_TITLE_OPTIONS_BEDTIME_SYSTEM", default)

    @property
    def PROMPT_TITLE_OPTIONS_BEDTIME_USER(self) -> str:
        default = (
            "Story idea: {story_prompt}\n\n"
            "Generate 6 unique, magical, and wonder-filled bedtime book titles (2 to 6 words each) for this story idea. "
            "Ensure they vary in tone: some adventurous, some cozy, some magical, some funny or silly, and some dreamy. "
            "JSON array of strings only."
        )
        return self._get_prompt("PROMPT_TITLE_OPTIONS_BEDTIME_USER", default)

    # ── Chip Generation Prompts ──────────────────────────────────────────────
    @property
    def PROMPT_CHIPS_Q1_SYSTEM(self) -> str:
        default = (
            "You are an expert at generating personalized relationship choices for a storybook app. "
            "Return EXACTLY 8 distinct 'Who is this for?' options. "
            "They should be broad enough to be useful but specific enough to be emotionally resonant. "
            "For example: 'My mother', 'My grandmother', 'My mother figure', etc. "
            "Return ONLY a JSON array of strings. No markdown formatting. No explanation."
        )
        return self._get_prompt("PROMPT_CHIPS_Q1_SYSTEM", default)

    @property
    def PROMPT_CHIPS_Q1_USER(self) -> str:
        default = (
            "OCCASION: '{occasion_clean}'\n\n"
            "Generate 8 tailored 'Who is this for?' relationship labels appropriate for this occasion. "
            "Keep them concise (e.g., 'My husband', 'My long-distance boyfriend'). "
            "If the occasion is generic, provide a diverse mix (child, partner, parent, friend, self, etc.)."
        )
        return self._get_prompt("PROMPT_CHIPS_Q1_USER", default)

    @property
    def PROMPT_CHIPS_Q2_SYSTEM(self) -> str:
        default = (
            "You generate emotionally resonant reason-chips for a personalised storybook app. "
            "Each chip is the reason someone wants to create this story — the emotional motivation behind it. "
            "Return ONLY a JSON array of exactly 6 strings. "
            "No preamble, no markdown, no explanation. JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q2_SYSTEM", default)

    @property
    def PROMPT_CHIPS_Q2_USER(self) -> str:
        default = (
            "Story recipient: '{q1}'. Reader will be {aud_label}.\n"
            "Relationship emotional context: {rel_note}.\n"
            "{occasion_line}\n"
            "Generate 8 deeply specific emotional reasons someone would make this story for this person.\n"
            "RULES:\n"
            "- Each chip is 8-14 words, starting with 'I want to...' or 'I need to...' or 'I wish I had...'\n"
            "- Avoid generic phrases like 'express my love' or 'show I care'\n"
            "- Each chip should name a specific emotional need, unspoken truth, or relational wound/joy\n"
            "- Think: what would a real person actually be holding inside when they decide to make this?\n"
            "{occasion_rule}\n"
            "- At least 2 chips should feel slightly uncomfortable to say out loud — honest and raw\n"
            "- Make all 8 feel distinct from each other; no synonyms dressed differently\n"
            "JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q2_USER", default)

    @property
    def PROMPT_CHIPS_Q4_SYSTEM(self) -> str:
        default = (
            "You generate emotional tone chips for a personalised storybook app. "
            "Return ONLY a JSON array of exactly 6 strings. No preamble, no markdown. JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q4_SYSTEM", default)

    @property
    def PROMPT_CHIPS_Q4_USER(self) -> str:
        default = (
            "A person is making a storybook for {q1}{occasion_fragment}.\n"
            "Their reason: \"{q2}\"\n"
            "The reader is {aud_label}.\n\n"
            "Generate 8 distinct emotional tone chips for this storybook.\n\n"
            "FORMAT: each chip is ONE single emotional tone, 1–4 words.\n"
            "CORRECT examples: \"Proud\", \"Bittersweet\", \"Quietly triumphant\", \"Nostalgic\", \"Playful\", \"Tender\"\n"
            "WRONG examples: \"Proud but hesitant\", \"Warm and tender\", \"Bittersweet yet hopeful\" — no 'and', no 'but'\n\n"
            "HARD RULES:\n"
            "- ONE emotion per chip — never combine two feelings with 'and', 'but', 'yet', or a comma\n"
            "- All 8 must be emotionally distinct — no synonyms\n"
            "- Make them specific to '{q1}' and the reason '{q2}'\n"
            "- Forbidden words: heartwarming, uplifting, inspiring, touching\n"
            "JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q4_USER", default)

    @property
    def PROMPT_CHIPS_Q5_SYSTEM(self) -> str:
        default = (
            "You generate real-life setting chips for a personalised storybook app. "
            "Return ONLY a JSON array of exactly 6 strings. No preamble, no markdown. JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q5_SYSTEM", default)

    @property
    def PROMPT_CHIPS_Q5_USER(self) -> str:
        default = (
            "A person is making a storybook for: '{q1}' (reader is {aud_label}).\n"
            "Their reason: \"{q2}\"\n"
            "Emotional tone: '{q4}'\n"
            "{occasion_line}\n"
            "STEP 1 — internal reasoning only, do NOT output:\n"
            "The reason '{q2}' combined with the tone '{q4}' points to specific real moments "
            "in this person's life with '{q1}'. "
            "Think: what scenes in their ACTUAL shared history hold BOTH this exact reason AND this exact tone together? "
            "Not generic spaces for the relationship type — the specific moments THIS reason and THIS tone create. "
            "Where were they physically? What was happening? What time, what light, what were they doing? "
            "Find 6 scenes that are each different in location AND activity AND emotional register — "
            "but ALL sit at the intersection of this reason + this tone + this relationship.\n\n"
            "STEP 2 — output 8 chips from STEP 1.\n\n"
            "FORMAT: 6-11 words — [specific place] + [time or sensory detail] + [what is happening or the mood].\n"
            "Right level of specificity:\n"
            "  'Her kitchen at midnight, both of you not sleeping'\n"
            "  'A hospital corridor, your phone face-down on the seat'\n"
            "  'The rooftop you both went to when things got bad'\n\n"
            "HARD RULES:\n"
            "- Every chip must feel like it belongs ONLY to '{q1}' + '{q2}' + '{q4}' together — "
            "change any one of the three and the chip no longer fits\n"
            "- No two chips in the same space category (no two rooms, no two outdoor walks, no two vehicles)\n"
            "- Every chip must name a sensory detail: light, sound, smell, texture, or temperature\n"
            "- At least 1 in-transit or threshold space (car ride, doorway, train, corridor, stairwell)\n"
            "- At least 1 chip that feels surprising — an unlikely place that is emotionally undeniable\n"
            "- Zero generic chips: ban 'quiet evening at home', 'beach at sunset', 'coffee shop morning'\n"
            "JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q5_USER", default)

    @property
    def PROMPT_CHIPS_Q6_SYSTEM(self) -> str:
        default = (
            "You generate personality quirk chips for a personalised storybook app. "
            "Each chip names a specific, vivid human trait that makes a character feel real and loved. "
            "Return ONLY a JSON array of exactly 12 strings. "
            "No preamble, no markdown, no explanation. JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q6_SYSTEM", default)

    @property
    def PROMPT_CHIPS_Q6_USER(self) -> str:
        default = (
            "Story is for: '{q1}'. Emotional reason: '{q2}'. Tone: '{q4}'. Setting: '{q5}'.{occasion_line}\n"
            "Generate 15 personality quirk chips that feel specific to the kind of person who'd be in this story.\n"
            "RULES:\n"
            "- Each chip is 2-5 words — present-tense verb phrase (e.g. 'Always hums when nervous', 'Never leaves without hugging')\n"
            "- Mix different categories: physical habits, emotional tendencies, social quirks, funny flaws, endearing behaviours\n"
            "- At least 3 quirks should feel gently funny — the kind people bring up at birthday speeches\n"
            "- At least 3 quirks should feel deeply tender — the things you'd miss most if they were gone\n"
            "- At least 2 quirks should feel grounded in the setting ('{q5}') — behaviours that only make sense in that specific place or moment\n"
            "- At least 2 quirks should feel specific to the relationship context (e.g. for 'My child': childhood rituals, bedtime habits)\n"
            "- Avoid generic traits like 'kind', 'generous', 'hardworking' — show behaviours, not adjectives\n"
            "- Each quirk should be immediately recognisable — something real people actually do\n"
            "- Make all 15 feel distinct; no near-repeats\n"
            "JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q6_USER", default)

    @property
    def PROMPT_CHIPS_Q7_SYSTEM(self) -> str:
        default = (
            "You generate inner journey chips for a personalised storybook app. "
            "Each chip names the emotional transformation the central character lives through. "
            "Return ONLY a JSON array of exactly 6 strings. "
            "No preamble, no markdown, no explanation. JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q7_SYSTEM", default)

    @property
    def PROMPT_CHIPS_Q7_USER(self) -> str:
        default = (
            "Story is for: '{q1}'. Reason: '{q2}'. Tone: '{q4}'. Setting: '{q5}'.\n"
            "{occasion_line}"
            "\nGenerate 8 inner journey chips — the emotional arc the character lives in this story.\n"
            "RULES:\n"
            "- Each chip is 5-9 words starting with 'They...' (e.g. 'They learn to trust their own voice')\n"
            "- The journey must feel earned by reason + tone + setting + occasion together\n"
            "- Each chip names a specific internal transformation, not a plot event\n"
            "- At least 2 involve releasing something (fear, guilt, distance, resentment, old identity)\n"
            "- At least 2 involve finding or reclaiming something (courage, identity, belonging, worth)\n"
            "- At least 1 feels quiet and internal — a soft shift, not a dramatic breakthrough\n"
            "- Generate fresh, varied chips each session — avoid the same journeys as last time\n"
            "- All 8 emotionally distinct — different internal stakes\n"
            "JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q7_USER", default)

    @property
    def PROMPT_CHIPS_Q8_SYSTEM(self) -> str:
        default = (
            "You generate ending-feel chips for a personalised storybook app. "
            "Each chip names the exact emotional state the reader is left in when the last page turns. "
            "Return ONLY a JSON array of exactly 6 strings. "
            "No preamble, no markdown, no explanation. JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q8_SYSTEM", default)

    @property
    def PROMPT_CHIPS_Q8_USER(self) -> str:
        default = (
            "Story is for: '{q1}'. Reason: '{q2}'. Tone: '{q4}'. Inner journey: '{q7}'.\n"
            "{occasion_line}"
            "\nGenerate 8 ending-feel chips — what the reader feels when the story closes.\n"
            "RULES:\n"
            "- Each chip is 4-8 words describing a specific felt emotional state\n"
            "- Feelings must emerge naturally from the journey — the honest consequence of the arc\n"
            "- At least 1 bittersweet — real endings are rarely pure joy or pure sadness\n"
            "- At least 1 quietly revelatory — a soft 'oh', not a loud 'wow'\n"
            "- At least 1 feels like permission — to love, to grieve, to let go, to begin again\n"
            "- Avoid greeting-card phrases — reach for felt specificity the reader didn't know they needed\n"
            "- Each session produce DIFFERENT endings — vary the emotional flavour widely\n"
            "- All 8 distinct; each a different flavour of resolution\n"
            "JSON array only."
        )
        return self._get_prompt("PROMPT_CHIPS_Q8_USER", default)

    # ── Page Image Prompts ───────────────────────────────────────────────────
    @property
    def PROMPT_EDIT_IMAGE_LAYOUT(self) -> str:
        from core.db import PromptKeys
        default = (
            "HORIZONTAL LANDSCAPE ORIENTATION ONLY. Wide 16:9 aspect ratio. "
            "Image width must be significantly greater than height. "
            "DO NOT generate a portrait or vertical image. "

            "CANVAS FILL — MANDATORY: The painted content must extend to every edge of the canvas. "
            "No outer margin. No outer border. No outer frame. No white space. No cream space. "
            "No padding at any edge — left, right, top, or bottom. "

            "This is a wide landscape storybook spread — one single continuous painted image. "
            "The only text that may appear anywhere in this image is the title and story text described "
            "at the end of these instructions. No other words, letters, numbers, or markings of any kind. "

            "The left three-quarters of the image is a full cinematic storybook illustration — "
            "vivid, immersive, painted edge-to-edge from top to bottom and from the left canvas edge rightward. "

            "{char_ref_note}"

            "Illustrate this scene: {scene_clean}. "

            "Art style: {art_style_prompt}, rich vibrant colours, highly detailed painterly art, "
            "atmospheric depth, magical fairytale aesthetics. "

            "Keep all characters and scene elements within the left illustration area. "

            "Moving toward the right, the illustration colours thin and dissolve organically "
            "into warm cream-ivory, like wet watercolour bleeding softly into dry parchment paper. "
            "This transition is gradual, organic, and completely painterly — "
            "no separator line, no border, no hard edge, no geometric division, "
            "no rectangular outline, no box frame, no shadow box, no panel border of any kind. "
            "The parchment surface is the natural bare canvas where the colour has washed away — "
            "it is not a box or card placed on top of the image. "

            "The rightmost quarter of the image is a warm ivory cream aged parchment surface with subtle grain texture. "
            "No border, no outline, no frame, no edge line, no shadow. "
            "No characters or scene elements appear here. "
            "It feels like one continuous painting — the watercolour simply fades into bare parchment. "

            "MANDATORY TEXT — both elements below MUST be visibly hand-painted on the parchment surface: "

            'Near the top of the parchment, hand-paint "{title}" '
            "in large flowing copperplate calligraphy — "
            "expressive thin-and-thick strokes, fairytale-book styling, warm sepia ink. "
            "Leave generous breathing space below it. "
            "Add a small delicate ornamental flourish divider beneath it. "

            'Below the flourish, hand-paint "{body_formatted}" '
            "in graceful handwritten italic serif calligraphy, warm sepia ink, "
            "centred on the parchment, naturally wrapped, comfortable line spacing. "

            "Both text elements must be clearly visible and readable. "
            "All lettering is physically hand-painted onto the parchment — not digital fonts, not printed type. "
            "DO NOT draw a book shape, spine, page curl, torn edge, or any border around the parchment. "
            "The entire image from left edge to right edge is one single continuous watercolour painting."
        )
        return self._get_prompt(PromptKeys.PROMPT_EDIT_IMAGE_LAYOUT, default)

    # ── Relationship Note Inference ──────────────────────────────────────────
    @property
    def PROMPT_CHIPS_REL_NOTE_SYSTEM(self) -> str:
        default = (
            "You describe the emotional dynamics of personal relationships for a personalised storybook app. "
            "Given a relationship label (e.g. 'My brother', 'My therapist', 'My childhood friend'), "
            "write ONE sentence (15–25 words) describing the core emotional texture of that bond — "
            "what it typically carries: closeness, tension, shared history, longing, pride, complexity, or tenderness. "
            "Be specific, emotionally honest, and human. "
            "Return ONLY the sentence. No preamble. No quotes. No explanation."
        )
        return self._get_prompt("PROMPT_CHIPS_REL_NOTE_SYSTEM", default)


# ─────────────────────────────────────────────────────────────────────────────
# GLOBAL SETTINGS INSTANCE
# ─────────────────────────────────────────────────────────────────────────────

settings = Settings()

# ─────────────────────────────────────────────────────────────────────────────
# DYNAMIC MODULE-LEVEL GETATTR (PEP 562)
# ─────────────────────────────────────────────────────────────────────────────

def __getattr__(name: str) -> Any:
    """Dynamically resolves any config variables accessed at module level."""
    if hasattr(settings, name):
        return getattr(settings, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ─────────────────────────────────────────────────────────────────────────────
# RESOLVE DYNAMIC ENUMS & MAPPINGS FOR HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def auto_audience_for_q1(q1_value: str) -> str:
    choices = settings.AUDIENCE_CHOICES
    if q1_value == "My child":   return choices[0]
    if q1_value == "My parents": return choices[2]
    return choices[1]


def auto_art_style_for_tone_and_audience(tone: str, audience: str) -> str:
    choices = settings.ART_STYLE_CHOICES
    if audience and "Kids" in audience:        return choices[5]
    if tone and "Magical" in tone:             return choices[0]
    if tone and "Triumphant" in tone:          return choices[1]
    if tone and "nostalgic" in tone.lower():   return choices[2]
    return choices[0]


def auto_voice_mode_for_q1(q1_value: str) -> str:
    choices = settings.VOICE_MODE_CHOICES
    if q1_value == "Myself":
        return choices[2]
    if q1_value in ("My partner", "My best friend", "My work team"):
        return choices[1]
    return choices[0]


__all__ = [
    "settings",
    "OPENROUTER_API_KEY", "RUNPOD_API_KEY", "RUNPOD_ENDPOINT_ID", "PORTRAIT_ENDPOINT_ID",
    "OPENROUTER_URL", "RUNPOD_BASE", "RUNPOD_URL", "PORTRAIT_BASE", "PORTRAIT_URL",
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION", "S3_BUCKET",
    "CHIP_MODEL", "BEDTIME_STORY_MODEL", "BEDTIME_OCCASION",
    "OCCASION_MAP", "OCCASION_CHOICES", "Q1_CHOICES",
    "AUDIENCE_PRESETS", "AUDIENCE_CHOICES", "ART_STYLE_CHOICES", "ART_STYLE_LABEL_MAP",
    "VOICE_MODES", "VOICE_MODE_CHOICES", "VOICE_MODE_DEFAULT",
    "BEDTIME_ART_STYLES", "BEDTIME_ART_STYLE_CHOICES", "BEDTIME_ART_STYLE_DEFAULT",
    "ROLE_CHOICES", "Q2_FALLBACK", "Q4_FALLBACK", "Q5_FALLBACK", "Q6_FALLBACK",
    "Q7_FALLBACK", "Q8_FALLBACK", "auto_audience_for_q1", "auto_art_style_for_tone_and_audience",
    "auto_voice_mode_for_q1"
]
