"""Contract conformance: the real gateway must implement contracts/openapi.json exactly.

Owned by the integrator. The backend may not edit this file; if it disagrees with the
contract it files a request in coordination/REQUESTS.md.
"""

import json
from pathlib import Path

import pytest

from sensorsense.contracts.endpoints import API_PREFIX, ENDPOINTS

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))

gateway = pytest.importorskip("sensorsense.services.gateway.app",
                              reason="gateway not implemented yet")


@pytest.fixture(scope="module")
def live_openapi() -> dict:
    return gateway.create_app().openapi()


def _response_ref(op: dict, status: int) -> str | None:
    content = op.get("responses", {}).get(str(status), {}).get("content", {})
    schema = content.get("application/json", {}).get("schema", {})
    return json.dumps(schema, sort_keys=True) if schema else None


@pytest.mark.parametrize("endpoint", ENDPOINTS, ids=lambda e: e.operation_id)
def test_endpoint_implemented_as_contracted(endpoint, live_openapi):
    path = API_PREFIX + endpoint.path
    method = endpoint.method.lower()
    assert path in live_openapi["paths"], f"missing path {path}"
    assert method in live_openapi["paths"][path], f"missing {endpoint.method} {path}"
    live = live_openapi["paths"][path][method]
    spec = CONTRACT["paths"][path][method]
    assert str(endpoint.status_code) in live["responses"], "wrong success status code"
    assert _response_ref(live, endpoint.status_code) == \
        _response_ref(spec, endpoint.status_code), "response schema differs from contract"
    live_params = {(p["name"], p["in"]) for p in live.get("parameters", [])}
    spec_params = {(p["name"], p["in"]) for p in spec.get("parameters", [])}
    assert spec_params <= live_params, f"missing parameters {spec_params - live_params}"


def test_component_schemas_match_contract(live_openapi):
    contract_schemas = CONTRACT["components"]["schemas"]
    live_schemas = live_openapi["components"]["schemas"]
    for name, schema in contract_schemas.items():
        if name in ("HTTPValidationError", "ValidationError"):
            continue
        assert name in live_schemas, f"schema {name} missing"
        assert live_schemas[name] == schema, f"schema {name} differs from contract"


def test_errors_are_problem_json():
    from fastapi.testclient import TestClient

    client = TestClient(gateway.create_app())
    res = client.get(f"{API_PREFIX}/assets/does-not-exist")
    assert res.status_code == 404
    assert res.headers["content-type"].startswith("application/problem+json")
    body = res.json()
    assert body["status"] == 404 and body["title"]
