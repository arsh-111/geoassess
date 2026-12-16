"""v0.8 sign-on: bearer tokens, roles and tenancy (local RSA key, no identity provider)."""

from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from sensorsense.services.common import auth

from .conftest import API

pytestmark = pytest.mark.integration
ISSUER, AUDIENCE = "https://idp.example.test", "sensorsense-api"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(role="viewer", org="acme", name="ana@acme.test", **over) -> dict:
    claims = {"iss": ISSUER, "aud": AUDIENCE, "sub": name, "email": name, "roles": [role],
              "org": org, "exp": int(time.time()) + 600, **over}
    return {"Authorization": "Bearer " + jwt.encode(claims, KEY, algorithm="RS256")}


@pytest.fixture(scope="module")
def secured(database):
    mp = pytest.MonkeyPatch()
    for k, v in {"AUTH": "oidc", "OIDC_ISSUER": ISSUER, "OIDC_AUDIENCE": AUDIENCE,
                 "OIDC_CLIENT_ID": "sensorsense-web"}.items():
        mp.setenv(f"SENSORSENSE_{k}", v)
    mp.setattr(auth, "_signing_key", lambda _token, _cfg: KEY.public_key())
    from sensorsense.services.gateway.app import create_app

    with TestClient(create_app()) as c:
        yield c
    mp.undo()


def test_tokens_and_roles(secured):
    cfg = secured.get(f"{API}/auth/config").json()
    assert cfg["enabled"] and cfg["client_id"] == "sensorsense-web"
    r = secured.get(f"{API}/assets")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    expired = token(exp=int(time.time()) - 600)
    assert secured.get(f"{API}/assets", headers=expired).status_code == 401
    other = jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "sub": "x", "roles": ["admin"],
                        "exp": int(time.time()) + 600},
                       rsa.generate_private_key(public_exponent=65537, key_size=2048), "RS256")
    assert secured.get(f"{API}/assets",
                       headers={"Authorization": f"Bearer {other}"}).status_code == 401
    assert secured.get(f"{API}/assets", headers=token(role="guest")).status_code == 403
    assert secured.get(f"{API}/assets", headers=token()).status_code == 200
    body = {"name": "Viewer try", "type": "dam", "with_demo_data": False}
    assert secured.post(f"{API}/assets", json=body, headers=token("engineer")).status_code == 403


def test_tenancy_and_audit_identity(secured):
    made = secured.post(f"{API}/assets", json={"name": "Acme dam", "type": "dam", "seed": 3},
                        headers=token("admin"))
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    acme, rival = token("engineer"), token("admin", org="rival", name="bo@rival.test")
    assert [a["id"] for a in secured.get(f"{API}/assets", headers=acme).json()["items"]] == [aid]
    assert secured.get(f"{API}/assets", headers=rival).json()["items"] == []
    assert secured.get(f"{API}/assets/{aid}", headers=rival).status_code == 404
    assert secured.delete(f"{API}/assets/{aid}", headers=rival).status_code == 404
    # the assistant cannot reach another organisation's asset through a tool either
    ans = secured.post(f"{API}/assets/{aid}/ask", json={"question": "status?"}, headers=rival)
    assert ans.status_code == 404

    code = secured.get(f"{API}/assets/{aid}/sensors", headers=acme).json()[0]["code"]
    ts = secured.get(f"{API}/assets/{aid}/sensors/{code}/readings",
                     params={"freq": "h", "layer": "raw"}, headers=acme).json()["timestamps"][-1]
    r = secured.post(f"{API}/assets/{aid}/sensors/{code}/reading-flags", headers=acme,
                     json={"timestamps": [ts], "reason": "spike", "by": "someone else"})
    assert r.status_code == 200, r.text
    events = secured.get(f"{API}/assets/{aid}/audit", headers=acme).json()["items"]
    assert events[0]["actor"] == "ana@acme.test"


def test_assistant_tools_respect_tenancy(secured):
    from sensorsense.assistant.tools import run_tool

    aid = secured.get(f"{API}/assets", headers=token()).json()["items"][0]["id"]
    t = auth._current.set(auth.Principal("bo", "bo", "rival", "admin"))
    try:
        assert "not found" in run_tool("asset_status", {"asset_id": aid})["error"]
    finally:
        auth._current.reset(t)


def test_half_configured_oidc_fails_closed(monkeypatch):
    monkeypatch.setenv("SENSORSENSE_AUTH", "oidc")
    monkeypatch.delenv("SENSORSENSE_OIDC_ISSUER", raising=False)
    with pytest.raises(RuntimeError, match="SENSORSENSE_OIDC_ISSUER"):
        auth.settings()
