"""
LLM client — OpenRouter via OpenAI-compatible SDK.
"""
import time
import logging
from openai import AsyncOpenAI
from core.config import settings
from core.http_client import get_http_client

logger = logging.getLogger("story_api")

async def get_openai_client():
    """Return a singleton AsyncOpenAI client that uses the global connection pool."""
    http_client = await get_http_client()
    return AsyncOpenAI(
        base_url=settings.OPENROUTER_BASE_URL,
        api_key=settings.OPENROUTER_API_KEY,
        http_client=http_client,
        default_headers={
            "HTTP-Referer": "https://your-site.com",
            "X-Title": "Story Generator API",
        },
    )

async def call_llm(*, model: str, messages: list, temperature: float = 0.7, timeout: int = 120, purpose: str, max_retries: int = 4, **kwargs):
    """Generic LLM caller with exponential backoff retries and basic logging."""
    last_error: Exception | None = None
    client = await get_openai_client()
    
    for attempt in range(1, max_retries + 1):
        start = time.time()
        try:
            logger.info("[LLM_START] purpose=%s model=%s attempt=%d/%d", purpose, model, attempt, max_retries)
            resp = await client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                timeout=timeout,
                **kwargs
            )
            logger.info(
                "[LLM_OK] purpose=%s model=%s duration_s=%.2f",
                purpose,
                model,
                time.time() - start,
            )
            return resp
        except Exception as e:
            last_error = e
            duration = time.time() - start
            
            # Exponential backoff: 1s, 2s, 4s...
            wait_time = 2 ** (attempt - 1)
            
            if attempt < max_retries:
                logger.warning(
                    "[LLM_RETRY] purpose=%s model=%s attempt=%d/%d failed (%.2fs): %s. Waiting %.1fs...",
                    purpose, model, attempt, max_retries, duration, e, wait_time
                )
                import asyncio
                await asyncio.sleep(wait_time)
            else:
                logger.error(
                    "[LLM_FAIL] purpose=%s model=%s attempt=%d/%d failed (%.2fs): %s",
                    purpose, model, attempt, max_retries, duration, e
                )
    
    if last_error:
        raise last_error
    raise RuntimeError("LLM call failed after multiple attempts without an exception.")
