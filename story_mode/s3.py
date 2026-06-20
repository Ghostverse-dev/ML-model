"""
s3.py — AWS S3 helpers for character image storage in Story Mode.

Layout: users/{user_id}/characters/{character_name}_{uuid}.png

Reads credentials from environment variables:
    AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_REGION, S3_BUCKET
"""
from __future__ import annotations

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

_S3_URL_TEMPLATE     = "https://{bucket}.s3.amazonaws.com/{key}"
_SAFE_COMPONENT_RE   = re.compile(r"[^A-Za-z0-9._-]+")


# ── Component normalizer ──────────────────────────────────────────────────────

def _normalize_component(value: str, label: str) -> str:
    """Strip unsafe characters from a path component."""
    cleaned = _SAFE_COMPONENT_RE.sub("_", value.strip())
    if not cleaned:
        raise ValueError(f"{label} must not be empty after normalization (got: {value!r})")
    return cleaned


# ── S3 client singleton ───────────────────────────────────────────────────────

def get_s3_client():
    """Return a boto3 S3 client dynamically configured with the latest settings."""
    return boto3.client(
        "s3",
        region_name=settings.AWS_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        config=Config(
            retries={"max_attempts": 3, "mode": "standard"},
            max_pool_connections=20,
        ),
    )


# ── Key / URL builders ────────────────────────────────────────────────────────

def build_character_key(user_id: str, character_name: str, character_id: str) -> str:
    """
    Canonical S3 key for a character image.
    Layout: users/{user_id}/characters/{character_name}_{character_id}.png
    """
    user_part = _normalize_component(user_id, "user_id")
    name_part = _normalize_component(character_name, "character_name").lower()
    return f"users/{user_part}/characters/{name_part}_{character_id}.png"


def build_character_meta_key(character_key: str) -> str:
    """
    Derive the S3 key for the character metadata JSON sidecar.
    e.g. users/u1/characters/shashi_abc123.png
      -> users/u1/characters/shashi_abc123_meta.json
    """
    if character_key.endswith(".png"):
        return character_key[:-4] + "_meta.json"
    return character_key + "_meta.json"


def build_user_characters_prefix(user_id: str) -> str:
    """S3 prefix that contains all character images for a user."""
    user_part = _normalize_component(user_id, "user_id")
    return f"users/{user_part}/characters/"


# ── Bedtime portrait key builders ─────────────────────────────────────────────

def build_bedtime_portrait_key(user_id: str, character_name: str, portrait_id: str) -> str:
    """
    Canonical S3 key for a bedtime AI portrait.
    Layout: users/{user_id}/bedtime/{character_name}_{portrait_id}.png
    """
    user_part = _normalize_component(user_id, "user_id")
    name_part = _normalize_component(character_name, "character_name").lower()
    return f"users/{user_part}/bedtime/{name_part}_{portrait_id}.png"


def build_bedtime_portrait_meta_key(portrait_key: str) -> str:
    """
    Derive the S3 key for the bedtime portrait metadata JSON sidecar.
    e.g. users/u1/bedtime/lohii_abc123.png -> users/u1/bedtime/lohii_abc123_meta.json
    """
    if portrait_key.endswith(".png"):
        return portrait_key[:-4] + "_meta.json"
    return portrait_key + "_meta.json"


def build_user_bedtime_prefix(user_id: str) -> str:
    """S3 prefix that contains all bedtime portraits for a user."""
    user_part = _normalize_component(user_id, "user_id")
    return f"users/{user_part}/bedtime/"


def build_image_url(key: str) -> str:
    """Construct the public HTTPS URL for an S3 object."""
    safe_key = quote(key, safe="/")
    return _S3_URL_TEMPLATE.format(bucket=settings.S3_BUCKET, key=safe_key)


def parse_character_key(key: str) -> dict[str, str] | None:
    """
    Extract character_name and character_id from an S3 key.
    Expected format: users/{user_id}/characters/{name}_{uuid}.png
    """
    parts = key.split("/")
    if len(parts) < 4:
        return None
    filename = parts[-1]
    if not filename.endswith(".png"):
        return None
    base = filename[:-4]   # strip .png
    if "_" not in base:
        return None
    name, _, char_id = base.rpartition("_")
    return {"character_name": name, "character_id": char_id, "key": key}


# ── Upload ────────────────────────────────────────────────────────────────────

def upload_file_to_s3(local_path: str, key: str, content_type: str = "image/png") -> str:
    """Upload a local file to S3 and return its public URL."""
    client = get_s3_client()
    try:
        client.upload_file(
            local_path,
            settings.S3_BUCKET,
            key,
            ExtraArgs={"ContentType": content_type},
        )
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 upload failed for key={key!r}: {exc}") from exc
    return build_image_url(key)


def upload_bytes_to_s3(data: bytes, key: str, content_type: str = "image/png") -> str:
    """Upload in-memory bytes directly to S3 and return its public URL."""
    client = get_s3_client()
    try:
        client.put_object(
            Bucket=settings.S3_BUCKET,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 bytes upload failed for key={key!r}: {exc}") from exc
    return build_image_url(key)


def upload_json_to_s3(data: dict, key: str) -> None:
    """Serialise data to JSON and upload it to S3 at key."""
    client = get_s3_client()
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    try:
        client.put_object(
            Bucket=settings.S3_BUCKET,
            Key=key,
            Body=body,
            ContentType="application/json",
        )
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 JSON upload failed for key={key!r}: {exc}") from exc


def download_json_from_s3(key: str) -> dict | None:
    """
    Download and parse a JSON object from S3.
    Returns None if the object does not exist.
    """
    client = get_s3_client()
    try:
        response = client.get_object(Bucket=settings.S3_BUCKET, Key=key)
        body = response["Body"].read()
        return json.loads(body)
    except ClientError as exc:
        error_code = exc.response.get("Error", {}).get("Code", "")
        if error_code in ("NoSuchKey", "404", "AccessDenied"):
            return None
        raise RuntimeError(f"S3 JSON download failed for key={key!r}: {exc}") from exc
    except Exception as exc:
        raise RuntimeError(f"S3 JSON download failed for key={key!r}: {exc}") from exc


# ── List ──────────────────────────────────────────────────────────────────────

def list_character_keys(user_id: str) -> list[str]:
    """Return all S3 keys under users/{user_id}/characters/."""
    client = get_s3_client()
    prefix = build_user_characters_prefix(user_id)
    keys: list[str] = []
    continuation_token: str | None = None

    while True:
        kwargs: dict = {"Bucket": settings.S3_BUCKET, "Prefix": prefix}
        if continuation_token:
            kwargs["ContinuationToken"] = continuation_token
        try:
            response = client.list_objects_v2(**kwargs)
        except (BotoCoreError, ClientError) as exc:
            raise RuntimeError(f"S3 list failed for user_id={user_id!r}: {exc}") from exc

        for obj in response.get("Contents") or []:
            k = obj.get("Key", "")
            if k and not k.endswith("/") and k.endswith(".png"):
                keys.append(k)

        if not response.get("IsTruncated"):
            break
        continuation_token = response.get("NextContinuationToken")

    return keys


def list_bedtime_portrait_keys(user_id: str) -> list[str]:
    """Return all S3 keys under users/{user_id}/bedtime/ (PNG portraits only)."""
    client = get_s3_client()
    prefix = build_user_bedtime_prefix(user_id)
    keys: list[str] = []
    continuation_token: str | None = None

    while True:
        kwargs: dict = {"Bucket": settings.S3_BUCKET, "Prefix": prefix}
        if continuation_token:
            kwargs["ContinuationToken"] = continuation_token
        try:
            response = client.list_objects_v2(**kwargs)
        except (BotoCoreError, ClientError) as exc:
            raise RuntimeError(f"S3 list failed for user_id={user_id!r}: {exc}") from exc

        for obj in response.get("Contents") or []:
            k = obj.get("Key", "")
            if k and not k.endswith("/") and k.endswith(".png"):
                keys.append(k)

        if not response.get("IsTruncated"):
            break
        continuation_token = response.get("NextContinuationToken")

    return keys


# ── Download ──────────────────────────────────────────────────────────────────

def download_file_to_bytes(key: str) -> bytes:
    """Download an S3 object directly into memory as bytes."""
    client = get_s3_client()
    try:
        response = client.get_object(Bucket=settings.S3_BUCKET, Key=key)
        return response["Body"].read()
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 download failed for key={key!r}: {exc}") from exc


# ── Delete ────────────────────────────────────────────────────────────────────

def delete_file_from_s3(key: str) -> None:
    """Delete an S3 object."""
    client = get_s3_client()
    try:
        client.delete_object(Bucket=settings.S3_BUCKET, Key=key)
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 delete failed for key={key!r}: {exc}") from exc
