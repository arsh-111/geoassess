from __future__ import annotations

import pytest

from sensorsense.contracts.catalog import ASSET_TYPES


@pytest.fixture(params=ASSET_TYPES)
def asset_type(request) -> str:
    return request.param
