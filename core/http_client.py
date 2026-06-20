import httpx
import logging
from typing import Optional
from core.config import settings

logger = logging.getLogger("storybook_api")

class HttpClient:
    _instance: Optional[httpx.AsyncClient] = None

    @classmethod
    async def get_client(cls) -> httpx.AsyncClient:
        if cls._instance is None:
            # Note: In most cases, it's better to initialize this in lifespan.
            # But a fallback lazy-init is helpful for testing.
            logger.info("Initializing global HTTP client (lazy)")
            cls._instance = httpx.AsyncClient(
                timeout=httpx.Timeout(60.0, connect=10.0),
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=20)
            )
        return cls._instance

    @classmethod
    async def close_client(cls):
        if cls._instance is not None:
            logger.info("Closing global HTTP client")
            await cls._instance.aclose()
            cls._instance = None

async def get_http_client() -> httpx.AsyncClient:
    return await HttpClient.get_client()
