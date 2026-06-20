"""
Configuration — reads from MongoDB runtime_config first, env vars as fallback.
"""
import os
import logging
from typing import Any, Optional
from dotenv import load_dotenv
from dotenv import load_dotenv

load_dotenv()

_config_logger = logging.getLogger("config")


class Settings:
    def __init__(self):
        self._mongo_uri = os.getenv("MONGO_URI", "")
        self._cache: dict = {}
        self._loaded = False

    # ── MongoDB lazy loader ───────────────────────────────────────────────────
    def _load(self):
        # Synchronous load is disabled to prevent blocking DNS resolution at startup.
        # Use async_load() during lifespan to populate the DB cache.
        pass

    async def async_load(self):
        """Asynchronously load config from MongoDB (used during app startup)."""
        if self._loaded:
            return
        if not self._mongo_uri:
            _config_logger.warning("[CONFIG] No MONGO_URI set — using env vars only.")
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
                doc = await client["storybook"]["runtime_config"].find_one({"_id": "app_config"})
                if doc:
                    self._cache = doc
                    _config_logger.info("[CONFIG] Loaded %d keys from MongoDB (storybook.runtime_config)", len(doc))
                else:
                    _config_logger.error("[CONFIG] Document '_id: app_config' NOT FOUND in storybook.runtime_config — falling back to env vars")
                break
            except Exception as e:
                _config_logger.warning("[CONFIG] Attempt %d/3 failed: %s", attempt, e)
                if attempt < 3:
                    await asyncio.sleep(2)
            finally:
                client.close()
        else:
            _config_logger.error("[CONFIG] All 3 attempts failed — falling back to env vars")
        self._loaded = True

    def _get(self, key: str, default: Any = None) -> Any:
        self._load()
        val = self._cache.get(key)
        if val is not None:
            return val
        
        # Fallback to env var
        env_val = os.getenv(key)
        if env_val is not None:
            # Simple auto-type conversion for env vars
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

    # ── LLM ──────────────────────────────────────────────────────────────────
    @property
    def OPENROUTER_API_KEY(self) -> str:
        return self._get("OPENROUTER_API_KEY", "")

    @property
    def OPENROUTER_BASE_URL(self) -> str:
        return self._get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")

    @property
    def OPENROUTER_API_URL(self) -> str:
        return f"{self.OPENROUTER_BASE_URL.rstrip('/')}/chat/completions"

    @property
    def STORY_MODEL(self) -> str:
        return self._get("STORY_MODEL", "openai/gpt-4o-mini-2024-07-18")

    @property
    def PROMPT_MODEL(self) -> str:
        return self._get("PROMPT_MODEL", "openai/gpt-4o-mini-2024-07-18")

    @property
    def VISUAL_INTELLIGENCE_ENABLED(self) -> bool:
        return bool(self._get("VISUAL_INTELLIGENCE_ENABLED", True))

    # ── Paths ─────────────────────────────────────────────────────────────────
    @property
    def TMP_ROOT(self) -> str:
        return self._get("TMP_ROOT", "tmp")

    # ── MongoDB ───────────────────────────────────────────────────────────────
    @property
    def MONGO_URI(self) -> str:
        return self._mongo_uri

    # ── RunPod ────────────────────────────────────────────────────────────────
    @property
    def RUNPOD_API_KEY(self) -> str:
        return self._get("RUNPOD_API_KEY", "")

    @property
    def RUNPOD_ENDPOINT_ID(self) -> str:
        return self._get("RUNPOD_ENDPOINT_ID", "")

    @property
    def RUNPOD_HIDREAM(self) -> str:
        return self._get("RUNPOD_HIDREAM", "")

    @property
    def RUNPOD_HIDREAM_URL(self) -> str:
        return self._get("RUNPOD_HIDREAM_URL", "https://api.runpod.ai/v2/hidream/run")

    @property
    def RUNPOD_HIDREAM_STATUS(self) -> str:
        return self._get("RUNPOD_HIDREAM_STATUS", "https://api.runpod.ai/v2/hidream/status/{}")

    @property
    def RUNPOD_FLUX_URL(self) -> str:
        return self._get("RUNPOD_FLUX_URL", "https://api.runpod.ai/v2/p-image-t2i/runsync")

    @property
    def RUNPOD_EDITS(self) -> str:
        return self._get("RUNPOD_EDITS", "")

    @property
    def RUNPOD_FACESWAP_URL(self) -> str:
        return self._get("RUNPOD_FACESWAP_URL", "https://api.runpod.ai/v2/290lxto68cyo54/runsync")

    @property
    def RUNPOD_BANANA_ENDPOINT(self) -> str:
        return self._get("RUNPOD_BANANA_ENDPOINT", "https://api.runpod.ai/v2/banana/runsync")

    @property
    def RUNPOD_SUBMIT_TIMEOUT_SECONDS(self) -> int:
        return int(self._get("RUNPOD_SUBMIT_TIMEOUT_SECONDS", 600))

    @property
    def RUNPOD_STATUS_TIMEOUT_SECONDS(self) -> int:
        return int(self._get("RUNPOD_STATUS_TIMEOUT_SECONDS", 180))

    @property
    def RUNPOD_SUBMIT_RETRIES(self) -> int:
        return int(self._get("RUNPOD_SUBMIT_RETRIES", 3))

    @property
    def RUNPOD_REFERENCE_MAX_DIMENSION(self) -> int:
        return int(self._get("RUNPOD_REFERENCE_MAX_DIMENSION", 2048))

    @property
    def RUNPOD_REFERENCE_JPEG_QUALITY(self) -> int:
        return int(self._get("RUNPOD_REFERENCE_JPEG_QUALITY", 100))

    # ── AWS S3 ────────────────────────────────────────────────────────────────
    @property
    def AWS_ACCESS_KEY_ID(self) -> str:
        return self._get("AWS_ACCESS_KEY_ID", "")

    @property
    def AWS_SECRET_ACCESS_KEY(self) -> str:
        return self._get("AWS_SECRET_ACCESS_KEY", "")

    @property
    def AWS_REGION(self) -> str:
        return self._get("AWS_REGION", "us-east-1")

    @property
    def S3_BUCKET(self) -> str:
        return self._get("S3_BUCKET", "nano-banana-ghostverse")

    @property
    def REFERENCE_IMAGE_STORAGE_DIR(self) -> str:
        return self._get("REFERENCE_IMAGE_STORAGE_DIR", "refs")

    # ── Image Generation ──────────────────────────────────────────────────────
    @property
    def TARGET_IMAGE_SIZE(self) -> int:
        return int(self._get("TARGET_IMAGE_SIZE", 512))

    @property
    def PAD_COLOR(self) -> tuple[int, int, int]:
        return (0, 0, 0)

    @property
    def NEGATIVE_PROMPT_GIST(self) -> str:
        return self._get("NEGATIVE_PROMPT_GIST", "blurry, low quality")

    @property
    def NEGATIVE_PROMPT_TEXT(self) -> str:
        return self._get(
            "NEGATIVE_PROMPT_TEXT",
            (
                "multiple legs, deformed fingers, blurry, low quality, low resolution, "
                "deformed eyes, distorted face, deformed mouth, extra limbs, fused fingers, "
                "mutated hands, missing fingers, disfigured, mutated, bad anatomy, bad proportions, "
                "poorly drawn, bad hands, bad face, watermark, signature, text, logo, nsfw, nude, "
                "sexual, worst quality, ugly, jpeg artifacts, pixelated"
            ),
        )

    @property
    def EXTRA_NEGATIVE_TERMS(self) -> list:
        return self._get(
            "EXTRA_NEGATIVE_TERMS",
            ["shirtless", "topless", "bare chest", "bare-chested", "bare torso", "exposed chest"],
        )

    @property
    def MAX_COVER_CHARACTERS(self) -> int:
        return int(self._get("MAX_COVER_CHARACTERS", 4))

    @property
    def COVER_COMPOSITION_NEGATIVE_PROMPT(self) -> str:
        return self._get(
            "COVER_COMPOSITION_NEGATIVE_PROMPT",
            (
                "unrelated characters, extra people, abstract symbolism, "
                "photorealistic stock imagery, cinematic lighting, "
                "realistic skin texture exaggeration, "
                "centered subject, head near top edge, full-body centered framing, "
                "subject occupying upper half, cluttered top composition, "
                "door frames or windows in upper third"
            )
        )

    @property
    def COVER_ANATOMY_NEGATIVE_PROMPT(self) -> str:
        return self._get(
            "COVER_ANATOMY_NEGATIVE_PROMPT",
            (
                "bad anatomy, broken anatomy, distorted anatomy, malformed body, "
                "deformed face, distorted face, asymmetrical face, malformed facial features, "
                "cross-eyed, lazy eye, asymmetrical eyes, distorted eyes, malformed eyes, "
                "bad hands, malformed hands, mutated hands, extra fingers, fused fingers, missing fingers, "
                "bad legs, malformed legs, twisted legs, extra limbs, missing limbs, disfigured limbs"
            )
        )

    # ── Page Layout ───────────────────────────────────────────────────────────
    @property
    def PAGE_LINE_LIMITS(self) -> dict:
        default = {"portrait": 12, "landscape": 8, "square": 10}
        return self._get("PAGE_LINE_LIMITS", default)


    @property
    def BRAND_TAGLINE_TEXT(self) -> str:
        return self._get(
            "BRAND_TAGLINE_TEXT",
            "Crafted on Ghostverse.ai"
        )

    @property
    def BRAND_TAGLINE_BG_FILL(self) -> tuple:
        val = self._get("BRAND_TAGLINE_BG_FILL", [80, 0, 100, 132])
        return tuple(val) if isinstance(val, list) else val

    @property
    def BRAND_LOGO_SIZE_RATIO(self) -> float:
        return float(self._get("BRAND_LOGO_SIZE_RATIO", 0.11))

    @property
    def BRAND_LOGO_FONT_STYLE(self) -> str:
        return self._get("BRAND_LOGO_FONT_STYLE", "playful")

    @property
    def QR_SIZE_RATIO(self) -> float:
        return float(self._get("QR_SIZE_RATIO", 0.14))

    @property
    def QR_MARGIN_RATIO(self) -> float:
        return float(self._get("QR_MARGIN_RATIO", 0.03))

    @property
    def DEFAULT_QR_URL(self) -> str:
        return self._get("DEFAULT_QR_URL", "https://talescraftco.com/")

    @property
    def BRAND_FONT_PRESETS(self) -> dict:
        default = {
            "classic_serif": ["Nunito-VariableFont_wght.ttf", "DejaVuSerif-Bold.ttf"],
            "modern_sans": ["Quicksand-VariableFont_wght.ttf", "DejaVuSans-Bold.ttf"],
            "soft_sans": ["Quicksand-VariableFont_wght.ttf", "DejaVuSans-Bold.ttf"],
            "playful": ["Nunito-VariableFont_wght.ttf", "Quicksand-VariableFont_wght.ttf", "DejaVuSans-Bold.ttf"],
        }
        return self._get("BRAND_FONT_PRESETS", default)

    @property
    def SESSION_TTL_SECONDS(self) -> int:
        return int(self._get("SESSION_TTL_SECONDS", "3600"))


settings = Settings()
