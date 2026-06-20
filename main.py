"""
main.py — ALL API (Combined)
Merges two complete APIs into one unified FastAPI application:

  1. Ghostverse.ai Nano API (Unified Story + Image Generation)
     - /characters/*       → Nano character upload w/ attire detection
     - /api/questionnaire/* → Ghost Memory Questionnaire
     - /gist/*             → Memory gist generation
     - /writing-style/*    → Writing style management
     - /hidream/*          → HiDream image generation
     - /titles/*           → Book title generation (Nano)
     - /flux/*             → Flux image generation
     - /faceswap/*         → Face swap
     - /edit/*             → Image editing
     - /coverback/*        → Cover & back generation (Nano)
     - /story/*            → Story text / prompts / HTML / images (Nano)

  2. Ghost Story Mode API (Quick Mode + Bedtime Mode)
     - /sm-characters/*    → Story Mode character upload w/ role & desc
     - /quick/*            → Quick Mode — Personalized emotional storybook
     - /bedtime/*          → Bedtime Mode — Kids bedtime adventure

Both APIs share the same .env and MongoDB URI but use separate databases:
  - Nano:       db "storybook"          (core.config.Settings)
  - Story Mode: db "quick_and_bedtime"  (story_mode.config.Settings)

Run with:
    python -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload

Docs: http://localhost:8000/docs
"""

import logging
import time
import uuid
import asyncio
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

# ── Nano API routers ──────────────────────────────────────────────────────────
from characters.router import router as characters_router
from api.questionnaire.router import router as questionnaire_router
from api.gist.router import router as gist_router
from writing_style.router import router as writing_style_router
from hidream.router import router as hidream_router
from titles.router import router as titles_router
from images.flux import router as flux_router
from images.faceswap import router as faceswap_router
from images.edit import router as edit_router
from images.cover_back import router as cover_back_router
from story.router import router as story_router

# ── Story Mode routers ────────────────────────────────────────────────────────
from story_mode.sm_characters import router as sm_characters_router
from story_mode.routers import quick as quick_router, bedtime as bedtime_router

# ── Nano utilities ────────────────────────────────────────────────────────────
from utils.image_utils import ORIENTATION_MAP
from writing_style.service import ttl_worker
from core.log_archiver import archiver_worker
from core.http_client import HttpClient

import os
from core.log_handler import MongoDBHandler

os.makedirs("logs", exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    handlers=[
        logging.FileHandler("logs/api.log", encoding="utf-8"),
        logging.StreamHandler(),
        MongoDBHandler()
    ]
)
logger = logging.getLogger("all_api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("ALL API starting up — Nano + Story Mode combined")

    # ── Initialize shared HTTP client ─────────────────────────────────────────
    await HttpClient.get_client()

    # ── Load both configs + ensure DB indexes in parallel ────────────────────
    from core.config import settings as nano_settings
    from story_mode.config import settings as sm_settings
    from core.db import ensure_indexes
    await asyncio.gather(
        nano_settings.async_load(),
        sm_settings.async_load(),
        ensure_indexes(),
    )

    # ── Pre-warm lunisolar occasion dates for the current year ───────────────
    from utils.date_utils import warm_occasion_cache
    asyncio.create_task(warm_occasion_cache())

    # ── Start Nano background workers ─────────────────────────────────────────
    asyncio.create_task(ttl_worker())
    asyncio.create_task(archiver_worker())

    yield

    await HttpClient.close_client()
    logger.info("ALL API shutting down")


app = FastAPI(
    title="Ghostverse.ai ALL API",
    version="3.0",
    description="""
## Ghostverse.ai — Combined API (ALL)

Merges the **Nano API** and **Ghost Story Mode API** into one unified service.

---

### 🧠 Nano API Endpoints

| Module            | Prefix              | Description                                   |
|-------------------|---------------------|-----------------------------------------------|
| Characters        | `/characters`       | Upload character photos (attire detection)    |
| Questionnaire     | `/api/questionnaire`| Ghost Memory questionnaire                    |
| Gist              | `/gist`             | Memory story gist generation                  |
| Writing Style     | `/writing-style`    | Writing style management                      |
| HiDream           | `/hidream`          | HiDream image generation                      |
| Titles            | `/titles`           | Book title generation                         |
| Flux              | `/flux`             | Flux image generation                         |
| FaceSwap          | `/faceswap`         | Face swap                                     |
| Image Edit        | `/edit`             | Image editing                                 |
| Cover & Back      | `/coverback`        | Cover and back cover generation               |
| Story             | `/story`            | Story text / prompts / HTML / images          |

---

### 📖 Story Mode Endpoints

| Module                  | Prefix           | Description                                        |
|-------------------------|------------------|----------------------------------------------------|
| SM Characters           | `/sm-characters` | Upload characters with **role** & **desc** for stories |
| Quick Mode              | `/quick`         | Personalized emotional storybook (10-step flow)    |
| Bedtime Mode            | `/bedtime`       | Kids bedtime adventure with AI portraits           |

---

> **Character Systems are separate:**
> - `/characters` → Nano system (attire detection, used by `/story` pipeline)
> - `/sm-characters` → Story Mode system (role/desc, used by `/quick` and `/bedtime` pipelines)
""",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Request Logger Middleware ─────────────────────────────────────────────────

@app.middleware("http")
async def request_logger(request: Request, call_next):
    request_id = uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    start = time.time()
    logger.info("[REQ] id=%s method=%s path=%s", request_id, request.method, request.url.path)
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.exception("[REQ_CRASH] id=%s error=%s", request_id, exc)
        raise
    duration = round((time.time() - start) * 1000, 2)
    logger.info("[RES] id=%s status=%s duration_ms=%s", request_id, response.status_code, duration)
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(httpx.TimeoutException)
async def httpx_timeout_handler(request: Request, exc: httpx.TimeoutException):
    logger.error("External service timeout | path=%s", request.url.path)
    return JSONResponse(
        status_code=504,
        content={"detail": "An external service timed out. Please try again."},
    )


@app.exception_handler(httpx.HTTPStatusError)
async def httpx_status_handler(request: Request, exc: httpx.HTTPStatusError):
    logger.error(
        "External service HTTP error | path=%s | upstream_status=%s",
        request.url.path, exc.response.status_code,
    )
    return JSONResponse(
        status_code=502,
        content={"detail": f"An external service returned an error ({exc.response.status_code}). Please try again."},
    )


@app.exception_handler(asyncio.TimeoutError)
async def asyncio_timeout_handler(request: Request, exc: asyncio.TimeoutError):
    logger.error("Asyncio timeout | path=%s", request.url.path)
    return JSONResponse(
        status_code=504,
        content={"detail": "Request timed out. Please try again."},
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled exception | path=%s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error. Please try again or contact support."},
    )


# ── Health & Root ─────────────────────────────────────────────────────────────

@app.get("/", tags=["Health"])
async def root():
    return {
        "message": "Ghostverse.ai ALL API v3.0 — Nano + Story Mode combined",
        "docs": "/docs",
        "apis": {
            "nano": {
                "characters":   "/characters",
                "questionnaire":"/api/questionnaire",
                "gist":         "/gist",
                "writing_style":"/writing-style",
                "hidream":      "/hidream",
                "titles":       "/titles",
                "flux":         "/flux",
                "faceswap":     "/faceswap",
                "edit":         "/edit",
                "coverback":    "/coverback",
                "story":        "/story",
            },
            "story_mode": {
                "sm_characters":"/sm-characters",
                "quick":        "/quick",
                "bedtime":      "/bedtime",
            },
        },
    }


@app.get("/health", tags=["Health"])
async def health():
    return {"status": "ok", "version": "3.0"}


@app.get("/orientations", tags=["Metadata"])
async def get_orientations():
    """List supported image orientations, aspect ratios, and dimensions"""
    return {"orientations": ORIENTATION_MAP}


# ── Register Nano Routers ─────────────────────────────────────────────────────
app.include_router(characters_router)
app.include_router(questionnaire_router)
app.include_router(gist_router, prefix="/gist", tags=["Gist"])
app.include_router(writing_style_router, prefix="/writing-style", tags=["Writing Style"])
app.include_router(hidream_router, prefix="/hidream", tags=["HiDream"])
app.include_router(titles_router, prefix="/titles", tags=["Titles"])
app.include_router(flux_router, prefix="/flux", tags=["Flux"])
app.include_router(faceswap_router, prefix="/faceswap", tags=["FaceSwap"])
app.include_router(edit_router, prefix="/edit", tags=["Edit"])
app.include_router(cover_back_router, prefix="/coverback", tags=["CoverBack"])
app.include_router(story_router, prefix="/story", tags=["Story"])

# ── Register Story Mode Routers ───────────────────────────────────────────────
app.include_router(sm_characters_router)   # /sm-characters
app.include_router(quick_router)            # /quick
app.include_router(bedtime_router)          # /bedtime