"""Public Python block library backed by the existing local storage root."""

import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from auth import DEV_AUTH, get_current_user
from services.code_executor import validate_code_security
from services.store import StoreBackend, get_store

router = APIRouter(prefix="/community/blocks", tags=["Community Python Blocks"])

BLOCK_CATEGORIES = (
    "Data Cleaning",
    "Feature Engineering",
    "Visualization",
    "Modeling",
    "Utilities",
)
BLOCK_ID_PATTERN = re.compile(r"^[a-f0-9]{32}$")
MAX_BLOCKS_PER_USER = 100
_storage_lock = threading.RLock()


class BlockInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    code: str = Field(min_length=1, max_length=20000)
    category: str = Field(min_length=1, max_length=40)
    tags: list[str] = Field(default_factory=list, max_length=10)
    author_name: Optional[str] = Field(default=None, max_length=80)
    author_avatar_url: Optional[str] = Field(default=None, max_length=500)


class BlockReport(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class PublishState(BaseModel):
    published: bool


def _blocks_directory(store: StoreBackend) -> Path:
    directory = Path(store.base_dir).resolve() / "community_blocks"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _block_path(store: StoreBackend, block_id: str) -> Path:
    if not BLOCK_ID_PATTERN.fullmatch(block_id):
        raise HTTPException(status_code=404, detail="Community block not found.")
    return _blocks_directory(store) / f"{block_id}.json"


def _read_block(store: StoreBackend, block_id: str) -> dict:
    path = _block_path(store, block_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Community block not found.")
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def _write_block(store: StoreBackend, block: dict) -> None:
    path = _block_path(store, block["id"])
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            suffix=".tmp",
            delete=False,
        ) as destination:
            temp_path = Path(destination.name)
            json.dump(block, destination, ensure_ascii=False)
        os.replace(temp_path, path)
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()


def _public_block(block: dict, include_code: bool = False) -> dict:
    result = {
        key: value
        for key, value in block.items()
        if key not in {"owner_uid"}
    }
    if not include_code:
        result.pop("code", None)
    return result


def _validated_fields(payload: BlockInput) -> dict:
    values = payload.model_dump()
    values["name"] = values["name"].strip()
    values["description"] = values["description"].strip()
    values["category"] = values["category"].strip()
    if not values["name"]:
        raise HTTPException(status_code=400, detail="Block name cannot be empty.")
    if values["category"] not in BLOCK_CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail=f"Choose a supported category: {', '.join(BLOCK_CATEGORIES)}.",
        )

    tags = []
    for tag in values["tags"]:
        cleaned = tag.strip()
        if cleaned and cleaned not in tags:
            if len(cleaned) > 30:
                raise HTTPException(status_code=400, detail="Block tags must be 30 characters or fewer.")
            tags.append(cleaned)
    values["tags"] = tags

    security_error = validate_code_security(values["code"])
    if security_error:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Python code validation failed",
                "details": security_error,
            },
        )
    return values


def _author_profile(uid: str, values: dict) -> tuple[str, Optional[str]]:
    if DEV_AUTH:
        return values.get("author_name") or uid, None

    try:
        from firebase_admin import auth as firebase_auth

        user = firebase_auth.get_user(uid)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not retrieve the authenticated user's public profile.",
        ) from exc

    photo_url = user.photo_url
    if photo_url and not photo_url.startswith("https://"):
        photo_url = None
    return user.display_name or uid, photo_url


def _require_owner(block: dict, uid: str) -> None:
    if block["owner_uid"] != uid:
        raise HTTPException(status_code=403, detail="Only the block creator can change this block.")


@router.get("/categories", dependencies=[Depends(get_current_user)])
async def list_block_categories():
    return list(BLOCK_CATEGORIES)


@router.get("/mine")
async def list_my_blocks(
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    directory = _blocks_directory(store)
    with _storage_lock:
        blocks = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in directory.glob("*.json")
        ]
    owned = [block for block in blocks if block.get("owner_uid") == uid]
    owned.sort(key=lambda item: item["updated_at"], reverse=True)
    return [_public_block(block, include_code=True) for block in owned]


@router.get("", dependencies=[Depends(get_current_user)])
async def list_public_blocks(
    search: str = Query(default="", max_length=100),
    category: Optional[str] = Query(default=None, max_length=40),
    sort: str = Query(default="recent", pattern="^(recent|popular)$"),
    store: StoreBackend = Depends(get_store),
):
    directory = _blocks_directory(store)
    query = search.casefold().strip()
    with _storage_lock:
        blocks = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in directory.glob("*.json")
        ]
    visible = [block for block in blocks if block.get("published")]
    if category and category != "all":
        visible = [block for block in visible if block["category"] == category]
    if query:
        visible = [
            block
            for block in visible
            if query in " ".join(
                [block["name"], block["description"], block["author_name"], *block["tags"]]
            ).casefold()
        ]
    if sort == "popular":
        visible.sort(key=lambda item: (item["use_count"], item["updated_at"]), reverse=True)
    else:
        visible.sort(key=lambda item: item["published_at"] or item["updated_at"], reverse=True)
    return [_public_block(block) for block in visible]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_block(
    payload: BlockInput,
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    values = _validated_fields(payload)
    directory = _blocks_directory(store)
    with _storage_lock:
        user_count = sum(
            1
            for path in directory.glob("*.json")
            if json.loads(path.read_text(encoding="utf-8")).get("owner_uid") == uid
        )
        if user_count >= MAX_BLOCKS_PER_USER:
            raise HTTPException(status_code=400, detail="You have reached the limit of 100 community blocks.")

        author_name, avatar_url = _author_profile(uid, values)
        now = datetime.now(timezone.utc).isoformat()
        block = {
            "id": uuid.uuid4().hex,
            "owner_uid": uid,
            "author_name": author_name,
            "author_avatar_url": avatar_url,
            "name": values["name"],
            "description": values["description"],
            "code": values["code"],
            "category": values["category"],
            "tags": values["tags"],
            "version": 1,
            "published": False,
            "created_at": now,
            "updated_at": now,
            "published_at": None,
            "use_count": 0,
        }
        _write_block(store, block)
    return _public_block(block, include_code=True)


@router.get("/{block_id}")
async def get_block(
    block_id: str,
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    block = _read_block(store, block_id)
    if not block["published"] and block["owner_uid"] != uid:
        raise HTTPException(status_code=404, detail="Community block not found.")
    return _public_block(block, include_code=True)


@router.put("/{block_id}")
async def update_block(
    block_id: str,
    payload: BlockInput,
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    values = _validated_fields(payload)
    with _storage_lock:
        block = _read_block(store, block_id)
        _require_owner(block, uid)
        changed = any(
            block[key] != values[key]
            for key in ("name", "description", "code", "category", "tags")
        )
        block.update({
            key: values[key]
            for key in ("name", "description", "code", "category", "tags")
        })
        if changed:
            block["version"] += 1
        block["updated_at"] = datetime.now(timezone.utc).isoformat()
        _write_block(store, block)
    return _public_block(block, include_code=True)


@router.post("/{block_id}/publish")
async def set_block_published(
    block_id: str,
    payload: PublishState,
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    with _storage_lock:
        block = _read_block(store, block_id)
        _require_owner(block, uid)
        block["published"] = payload.published
        block["updated_at"] = datetime.now(timezone.utc).isoformat()
        if payload.published:
            block["published_at"] = block["updated_at"]
        _write_block(store, block)
    return _public_block(block, include_code=True)


@router.post("/{block_id}/use", dependencies=[Depends(get_current_user)])
async def use_block(
    block_id: str,
    store: StoreBackend = Depends(get_store),
):
    with _storage_lock:
        block = _read_block(store, block_id)
        if not block["published"]:
            raise HTTPException(status_code=404, detail="Community block not found.")
        block["use_count"] += 1
        _write_block(store, block)
    return _public_block(block, include_code=True)


@router.post("/{block_id}/report", status_code=status.HTTP_201_CREATED)
async def report_block(
    block_id: str,
    payload: BlockReport,
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    block = _read_block(store, block_id)
    if not block["published"]:
        raise HTTPException(status_code=404, detail="Community block not found.")
    if block["owner_uid"] == uid:
        raise HTTPException(status_code=400, detail="You cannot report your own block.")
    report_path = _blocks_directory(store) / f"{block_id}.reports.jsonl"
    with _storage_lock:
        with report_path.open("a", encoding="utf-8") as reports:
            reports.write(json.dumps({
                "reporter_uid": uid,
                "reason": payload.reason.strip(),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }) + "\n")
    return {"reported": True}
