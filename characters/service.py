import asyncio
from core.s3 import (
    list_character_keys,
    delete_file_from_s3,
    copy_file_in_s3,
    parse_character_key,
    build_image_url,
    get_bucket_name
)

async def list_user_characters(user_id: str) -> list[dict]:
    bucket = get_bucket_name()
    keys = await asyncio.to_thread(list_character_keys, user_id)
    characters = []
    
    for key in keys:
        info = parse_character_key(key)
        if info:
            characters.append({
                "name": info["character_name"],
                "id": info["character_id"],
                "key": key,
                "url": build_image_url(bucket, key)
            })
            
    return characters

async def delete_user_character(user_id: str, key: str) -> None:
    # Basic validation: key must belong to the user
    prefix = f"users/{user_id}/characters/"
    if not key.startswith(prefix):
        raise ValueError(f"Key {key!r} does not belong to user {user_id!r}")
        
    # Archive: move from users/{uid}/characters/ to archive/{uid}/characters/
    archive_key = key.replace("users/", "archive/", 1)
    
    # In S3, a "move" is a copy followed by a delete
    await asyncio.to_thread(copy_file_in_s3, key, archive_key)
    await asyncio.to_thread(delete_file_from_s3, key)
