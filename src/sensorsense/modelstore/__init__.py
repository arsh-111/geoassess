"""Model store: fitted model parameters persisted per asset (skill ``model-store``).

- ``files``: filesystem layout ``<SENSORSENSE_MODEL_DIR>/<asset>/<kind>/<subject>/v<N>-<hash12>/``
  with ``meta.json`` + ``arrays.npz`` (no pickle), atomic writes, sha256 verification.
- ``store.ModelStore``: the implementation of the analytics' store protocol (get / put with
  validity checks), bound to one asset's ``AssetData``.
- ``registry``: summaries for the API, the active-models token used in results-cache keys and
  the asset/sensor lifecycle hooks.
- ``jobs``: background refits, one per asset at a time.
- ``hitcounts``: hits / misses / refits per asset, persisted in batches (migration 0006).
"""

from . import files, jobs, registry
from .hitcounts import counters, hit_ratio
from .store import ASSET_KINDS, KINDS, ModelStore, attach, is_due

__all__ = ["ASSET_KINDS", "KINDS", "ModelStore", "attach", "counters", "files", "hit_ratio",
           "is_due", "jobs", "registry"]
