import warnings

import pytest

from sensorsense.validation import generate

warnings.filterwarnings("ignore", category=FutureWarning)


@pytest.fixture(scope="session")
def dam():
    """Synthetic dam, development seed 7: (AssetData, GeneratedAsset)."""
    return generate("dam", 7)


@pytest.fixture(scope="session")
def dam_behaviour(dam):
    from sensorsense.analytics import behaviour

    return behaviour.assess(dam[0])
