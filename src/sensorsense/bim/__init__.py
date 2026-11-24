"""IFC-style BIM element models for every asset type (3D visualisation).

Every element has an IFC class, a deterministic 22-character IFC GlobalId (``ifc_guid``), a
property set and a triangulated mesh in local East-North-Up metres around the asset origin
(``up = 0`` at the asset's datum level); water bodies are dynamic ``water_surface`` elements.
Per-asset generators live in ``bim/<asset_type>.py`` and return dicts that validate against
``contracts.schemas.BimModel``; templates call them from ``scenario/templates``.
"""

from .geometry import ifc_guid, model_extent, triangle_count

__all__ = ["ifc_guid", "model_extent", "triangle_count"]
