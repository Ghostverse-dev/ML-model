"""
core/s3.py — AWS S3 client and character image storage logic.

Responsibilities:
  - Build and validate S3 keys using the canonical bucket layout:
      users/{user_id}/characters/{character_name}_{uuid}.png
  - Upload character reference images (never overwrite; UUID-versioned)
  - List all character keys for a user
  - Download individual S3 objects by key
  - Build public-facing image URLs

All credentials are sourced strictly from environment variables.
"""
from __future__ import annotations

import io
import json
import os
import re
from functools import lru_cache
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


from core.config import settings

# ── Internal constants ────────────────────────────────────────────────────────

_S3_URL_TEMPLATE = "https://{bucket}.s3.amazonaws.com/{key}"
_SAFE_COMPONENT_RE = re.compile(r"[^A-Za-z0-9._-]+")


# ── Environment helpers ───────────────────────────────────────────────────────

def _normalize_component(value: str, label: str) -> str:
    """
    Strip unsafe characters from a path component.
    Raises ValueError for empty results so callers get a clear message.
    """
    cleaned = _SAFE_COMPONENT_RE.sub("_", value.strip())
    if not cleaned:
        raise ValueError(f"{label} must not be empty after normalization (got: {value!r})")
    return cleaned


# ── Public accessors ──────────────────────────────────────────────────────────

def get_bucket_name() -> str:
    """Return the target S3 bucket name from the environment."""
    return settings.S3_BUCKET


@lru_cache(maxsize=1)
def get_s3_client():
    """
    Return a singleton boto3 S3 client.

    Cached with lru_cache so the TCP connection pool is reused across
    requests.  The cache is invalidated only on process restart.
    """
    return boto3.client(
        "s3",
        region_name=settings.AWS_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        config=Config(
            retries={"max_attempts": 3, "mode": "standard"},
            max_pool_connections=20,  # safe for concurrent FastAPI workers
        ),
    )


# ── Key / URL builders ────────────────────────────────────────────────────────

def build_character_key(user_id: str, character_name: str, character_id: str) -> str:
    """
    Construct the canonical S3 key for a character image.

    Layout: users/{user_id}/characters/{character_name}_{uuid}.png

    Args:
        user_id:        Caller-supplied user identifier.
        character_name: Human-readable character name (e.g. "shashi").
        character_id:   UUID string (hex or hyphenated) used for versioning.

    Returns:
        str: S3 object key (no leading slash).
    """
    user_part = _normalize_component(user_id, "user_id")
    name_part = _normalize_component(character_name, "character_name").lower()
    return f"users/{user_part}/characters/{name_part}_{character_id}.png"


def build_attire_meta_key(character_key: str) -> str:
    """
    Derive the S3 key for the attire metadata sidecar JSON from a character image key.

    e.g. users/u1/characters/sister_mary_abc123.png
      -> users/u1/characters/sister_mary_abc123_attire.json
    """
    if character_key.endswith(".png"):
        return character_key[:-4] + "_attire.json"
    return character_key + "_attire.json"


def build_user_characters_prefix(user_id: str) -> str:
    """Return the S3 prefix that contains all character images for a user."""
    user_part = _normalize_component(user_id, "user_id")
    return f"users/{user_part}/characters/"


def build_image_url(bucket: str, key: str) -> str:
    """Construct the public HTTPS URL for an S3 object."""
    safe_key = quote(key, safe="/")
    return _S3_URL_TEMPLATE.format(bucket=bucket, key=safe_key)


def parse_character_key(key: str) -> dict[str, str] | None:
    """
    Reverse-engineer a character name and ID from an S3 key.
    
    Expected format: users/{user_id}/characters/{name}_{uuid}.png
    """
    # Regex to match the filename part: {name}_{uuid}.png
    # name can contain underscores, so we split from the right
    parts = key.split("/")
    if len(parts) < 4:
        return None
    
    filename = parts[-1]
    if not filename.endswith(".png"):
        return None
    
    base = filename[:-4] # remove .png
    if "_" not in base:
        return None
        
    name, _, char_id = base.rpartition("_")
    return {
        "character_name": name,
        "character_id": char_id,
        "key": key
    }


# ── Upload ────────────────────────────────────────────────────────────────────

def upload_file_to_s3(
    local_path: str,
    key: str,
    content_type: str = "image/png",
) -> str:
    """
    Upload a local file to S3 and return its public URL.

    The object is uploaded with the given content_type.  ACL is left at
    the bucket default (private); pre-signed or public-read bucket policies
    govern actual access.

    Args:
        local_path:   Absolute or relative path to the file on disk.
        key:          S3 object key (from build_character_key).
        content_type: MIME type for the uploaded object.

    Returns:
        str: Public HTTPS URL of the uploaded object.

    Raises:
        RuntimeError: If the upload fails for any AWS reason.
    """
    bucket = get_bucket_name()
    client = get_s3_client()
    try:
        client.upload_file(
            local_path,
            bucket,
            key,
            ExtraArgs={"ContentType": content_type},
        )
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 upload failed for key={key!r}: {exc}") from exc

    return build_image_url(bucket, key)


def upload_json_to_s3(data: dict, key: str) -> None:
    """
    Serialise *data* to JSON and upload it to S3 at *key*.

    Args:
        data: Any JSON-serialisable dict.
        key:  S3 object key (typically from build_attire_meta_key).

    Raises:
        RuntimeError: If the upload fails.
    """
    bucket = get_bucket_name()
    client = get_s3_client()
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    try:
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
        )
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 JSON upload failed for key={key!r}: {exc}") from exc


def download_json_from_s3(key: str) -> dict | None:
    """
    Download and parse a JSON object from S3.

    Returns None (instead of raising) when the object does not exist, so
    callers can gracefully handle characters uploaded before this feature.

    Args:
        key: S3 object key.

    Returns:
        Parsed dict, or None if the object was not found.

    Raises:
        RuntimeError: On any AWS error other than NoSuchKey / 404.
    """
    bucket = get_bucket_name()
    client = get_s3_client()
    try:
        response = client.get_object(Bucket=bucket, Key=key)
        body = response["Body"].read()
        return json.loads(body)
    except ClientError as exc:
        error_code = exc.response.get("Error", {}).get("Code", "")
        if error_code in ("NoSuchKey", "404", "AccessDenied"):
            return None
        raise RuntimeError(f"S3 JSON download failed for key={key!r}: {exc}") from exc
    except (BotoCoreError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"S3 JSON download failed for key={key!r}: {exc}") from exc


# ── List ──────────────────────────────────────────────────────────────────────

def list_character_keys(user_id: str) -> list[str]:
    """
    Return all S3 keys under users/{user_id}/characters/.

    Handles pagination transparently.  Keys that represent directory
    placeholders (ending with '/') are excluded.

    Args:
        user_id: User identifier.

    Returns:
        List of S3 object keys (strings).

    Raises:
        RuntimeError: On any AWS error.
    """
    bucket = get_bucket_name()
    client = get_s3_client()
    prefix = build_user_characters_prefix(user_id)
    keys: list[str] = []
    continuation_token: str | None = None

    while True:
        kwargs: dict = {"Bucket": bucket, "Prefix": prefix}
        if continuation_token:
            kwargs["ContinuationToken"] = continuation_token

        try:
            response = client.list_objects_v2(**kwargs)
        except (BotoCoreError, ClientError) as exc:
            raise RuntimeError(f"S3 list failed for user_id={user_id!r}: {exc}") from exc

        for obj in response.get("Contents") or []:
            key = obj.get("Key", "")
            if key and not key.endswith("/"):
                keys.append(key)

        if not response.get("IsTruncated"):
            break
        continuation_token = response.get("NextContinuationToken")

    return keys


# ── Download ──────────────────────────────────────────────────────────────────

def download_file_from_s3(key: str, destination_path: str) -> None:
    """
    Download an S3 object to a local path.

    The parent directory of destination_path must already exist.

    Args:
        key:              S3 object key.
        destination_path: Absolute local path to write the file.

    Raises:
        RuntimeError: On any AWS error.
    """
    bucket = get_bucket_name()
    client = get_s3_client()
    try:
        client.download_file(bucket, key, destination_path)
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 download failed for key={key!r}: {exc}") from exc
def copy_file_in_s3(source_key: str, destination_key: str) -> None:
    """
    Copy an object in S3 from a source key to a destination key.

    Args:
        source_key:      Current S3 object key.
        destination_key: New S3 object key.

    Raises:
        RuntimeError: If the copy fails for any AWS reason.
    """
    bucket = get_bucket_name()
    client = get_s3_client()
    try:
        client.copy_object(
            Bucket=bucket,
            CopySource={"Bucket": bucket, "Key": source_key},
            Key=destination_key,
        )
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 copy failed from {source_key!r} to {destination_key!r}: {exc}") from exc



def delete_file_from_s3(key: str) -> None:
    """
    Permanently delete an object from S3.
    
    Args:
        key: S3 object key.
        
    Raises:
        RuntimeError: If the deletion fails for any AWS reason.
    """
    bucket = get_bucket_name()
    client = get_s3_client()
    try:
        client.delete_object(Bucket=bucket, Key=key)
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 delete failed for key={key!r}: {exc}") from exc


def download_file_to_bytes(key: str) -> bytes:
    """Download an S3 object directly into memory as bytes."""
    bucket = get_bucket_name()
    client = get_s3_client()
    try:
        response = client.get_object(Bucket=bucket, Key=key)
        return response["Body"].read()
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 download to bytes failed for key={key!r}: {exc}") from exc
