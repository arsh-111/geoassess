"""Test layout: ``tests/unit`` (one module, no database or HTTP) and ``tests/integration``
(database, API, full synthetic assets). Each test is marked by its folder, so
``pytest -m unit`` runs the fast suite and ``pytest -m integration`` the rest."""

from __future__ import annotations

from pathlib import Path

import pytest

_HERE = Path(__file__).parent


def pytest_collection_modifyitems(items):
    for item in items:
        top = Path(item.path).relative_to(_HERE).parts[0]
        if top in ("unit", "integration"):
            item.add_marker(getattr(pytest.mark, top))
