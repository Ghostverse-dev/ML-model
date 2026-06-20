import asyncio
import datetime
from core.db import db

import logging
logger = logging.getLogger("storybook_api")

async def archive_old_logs(days: int = 3):
    """
    Finds logs older than `days` and removes them from MongoDB.
    """
    cutoff_date = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    collection = db["system_logs"]
    
    # 1. Check how many records match
    query = {"timestamp": {"$lt": cutoff_date}}
    count = await collection.count_documents(query)
    
    if count == 0:
        return

    logger.info(f"[ARCHIVER] Found {count} logs older than {days} days. Deleting from MongoDB...")
    
    try:
        await collection.delete_many(query)
        logger.info("[ARCHIVER] Deletion complete.")
    except Exception as e:
        logger.error(f"[ARCHIVER] Failed to delete logs: {e}")


async def archiver_worker():
    """Background task loop that runs every 24 hours."""
    while True:
        try:
            await archive_old_logs(days=3)
        except Exception as e:
            logger.error(f"Archiver worker encountered an error: {e}")
        # Wait 24 hours before checking again
        await asyncio.sleep(24 * 60 * 60)
