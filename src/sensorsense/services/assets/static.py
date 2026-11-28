"""Static serving of downloaded library models at ``/static/models/<path>``.

Path-traversal safe: the resolved target must lie inside the models directory (symlinks that
point outside are refused too), only regular files are served, and errors are problem+json.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import library

router = APIRouter()
MEDIA_TYPES = {".glb": "model/gltf-binary", ".gltf": "model/gltf+json",
               ".json": "application/json", ".b3dm": "application/octet-stream",
               ".i3dm": "application/octet-stream", ".pnts": "application/octet-stream",
               ".cmpt": "application/octet-stream", ".subtree": "application/octet-stream",
               ".bin": "application/octet-stream", ".png": "image/png",
               ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".ktx2": "image/ktx2",
               ".webp": "image/webp"}


@router.get(library.STATIC_PREFIX + "/{path:path}", include_in_schema=False)
def static_model(path: str):
    not_found = StarletteHTTPException(status_code=404, detail="model file not found")
    if not path or "\x00" in path or "\\" in path:
        raise not_found
    root = library.models_dir().resolve()
    try:
        target = (root / path).resolve()
    except (OSError, ValueError):
        raise not_found from None
    if root not in target.parents or not target.is_file():
        raise not_found
    media = MEDIA_TYPES.get(target.suffix.lower())
    if media is None:
        raise not_found
    return FileResponse(target, media_type=media,
                        headers={"Cache-Control": "public, max-age=86400",
                                 "X-Content-Type-Options": "nosniff"})
