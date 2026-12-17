"""Static serving of downloaded library models at ``/static/models/<path>``.

Path-traversal safe: the resolved target must lie inside the models directory (symlinks that
point outside are refused too), only regular files are served, and errors are problem+json.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import library, service

router = APIRouter()
MEDIA_TYPES = {".glb": "model/gltf-binary", ".gltf": "model/gltf+json",
               ".json": "application/json", ".b3dm": "application/octet-stream",
               ".i3dm": "application/octet-stream", ".pnts": "application/octet-stream",
               ".cmpt": "application/octet-stream", ".subtree": "application/octet-stream",
               ".bin": "application/octet-stream", ".png": "image/png",
               ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".ktx2": "image/ktx2",
               ".webp": "image/webp"}


def _inside(root, path: str):
    if not path or "\x00" in path or "\\" in path:
        return None
    try:
        target = (root / path).resolve()
    except (OSError, ValueError):
        return None
    return target if root in target.parents and target.is_file() else None


@router.get(service.SCENE_PREFIX + "/{path:path}", include_in_schema=False)
def static_scene(path: str, request: Request):
    """Generated scene files. Versioned directories never change -> immutable caching; a
    pre-compressed ``.gz`` sibling is sent when the client accepts gzip."""
    root = service.scene_dir().resolve()
    target = _inside(root, path)
    media = MEDIA_TYPES.get(target.suffix.lower()) if target else None
    if target is None or media is None:
        raise StarletteHTTPException(status_code=404, detail="scene file not found")
    headers = {"Cache-Control": "public, max-age=31536000, immutable",
               "X-Content-Type-Options": "nosniff", "Vary": "Accept-Encoding"}
    gz = target.with_name(target.name + ".gz")
    if "gzip" in request.headers.get("accept-encoding", "") and gz.is_file():
        headers["Content-Encoding"] = "gzip"
        return FileResponse(gz, media_type=media, headers=headers)
    return FileResponse(target, media_type=media, headers=headers)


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
