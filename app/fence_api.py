"""Fence AR preview API: describe a fence, then fetch its USDZ (every finish, one selected) and a GLB per finish.

Model files are written on first download and kept in generated/ under an ID of the fence's parameters.
"""

from __future__ import annotations

import hashlib
import json
import threading
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .fence import FINISHES, HEIGHTS_FT, build_fence
from .fence_export import write_fence_glb, write_fence_usdz

GENERATED_DIR = Path(__file__).resolve().parent.parent / "generated" / "fence"
FENCE_VERSION = 4  # bump to invalidate cached models after geometry or material changes
MEDIA_TYPES = {"usdz": "model/vnd.usdz+zip", "glb": "model/gltf-binary"}

router = APIRouter()
_locks: dict[str, threading.Lock] = {}
_locks_lock = threading.Lock()


class FenceRequest(BaseModel):
    type: Literal["wood", "vinyl"]
    layout: Literal["section", "full"]  # one panel between two posts, or the whole fence around the yard
    width_ft: int = Field(ge=12, le=200)
    depth_ft: int = Field(ge=12, le=200)
    height_ft: int

    def key(self) -> dict:
        d = self.model_dump()
        if self.layout == "section":  # a section doesn't depend on the yard
            d.pop("width_ft"), d.pop("depth_ft")
        return d


class FinishInfo(BaseModel):
    id: str
    title: str
    swatch: str
    usdz_url: str  # the USDZ with this finish selected (all finishes are in it, for AR Quick Look's menu)
    glb_url: str  # this finish alone, for <model-viewer> and Scene Viewer


class FenceResponse(BaseModel):
    id: str
    finishes: list[FinishInfo]
    size_m: tuple[float, float, float]  # width, height, depth
    panels: int
    posts: int
    length_ft: float


@lru_cache(maxsize=32)
def _model(fence_id: str):
    meta = json.loads((GENERATED_DIR / f"{fence_id}.json").read_text())
    return build_fence(meta["type"], meta["layout"], meta.get("width_ft", 0), meta.get("depth_ft", 0), meta["height_ft"])


@router.post("/api/fences", response_model=FenceResponse)
def create_fence(req: FenceRequest) -> FenceResponse:
    if req.height_ft not in HEIGHTS_FT:
        raise HTTPException(422, f"height_ft must be one of {HEIGHTS_FT}")
    key = json.dumps({"v": FENCE_VERSION, **req.key()}, sort_keys=True)
    fence_id = hashlib.sha1(key.encode()).hexdigest()[:16]
    meta_path = GENERATED_DIR / f"{fence_id}.json"
    if not meta_path.exists():
        GENERATED_DIR.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(req.key()))
    model = _model(fence_id)
    lo, hi = model.bounds()
    return FenceResponse(
        id=fence_id,
        finishes=[FinishInfo(id=f, title=FINISHES[f].title, swatch=FINISHES[f].swatch,
                             usdz_url=f"/fence-models/{fence_id}/{f}.usdz", glb_url=f"/fence-models/{fence_id}/{f}.glb")
                  for f in model.finishes],
        size_m=tuple(round(float(hi[i] - lo[i]), 3) for i in range(3)),
        panels=model.panels, posts=model.posts, length_ft=round(model.length_ft, 1),
    )


def _ensure(fence_id: str, finish: str, ext: str) -> Path:
    path = GENERATED_DIR / f"{fence_id}.{finish}.{ext}"
    with _locks_lock:
        lock = _locks.setdefault(path.name, threading.Lock())
    with lock:
        if not path.exists():
            model = _model(fence_id)
            if finish not in model.finishes:
                raise HTTPException(404)
            tmp = path.with_suffix(f".tmp.{ext}")
            (write_fence_usdz(model, tmp, finish) if ext == "usdz" else write_fence_glb(model, tmp, finish))
            tmp.replace(path)
    return path


@router.api_route("/fence-models/{fence_id}/{finish}.{ext}", methods=["GET", "HEAD"])
async def get_fence_model(fence_id: str, finish: str, ext: str):
    if not fence_id.isalnum() or ext not in MEDIA_TYPES or finish not in FINISHES:
        raise HTTPException(404)
    if not (GENERATED_DIR / f"{fence_id}.json").exists():
        raise HTTPException(404, "Fence not found. Go back and choose it again.")
    path = await run_in_threadpool(_ensure, fence_id, finish, ext)
    return FileResponse(path, media_type=MEDIA_TYPES[ext], filename=f"fence-{finish.lower()}.{ext}")
