"""v0.8 sign-on, roles and tenancy. Off unless ``SENSORSENSE_AUTH=oidc``.

When on, every ``/api/v1`` request needs an OIDC access token (``Authorization: Bearer``)
from the configured issuer. Its signature (issuer JWKS), ``iss``, ``aud`` and ``exp`` are
checked; the role comes from ``SENSORSENSE_OIDC_ROLES_CLAIM`` (highest of viewer < engineer <
admin wins) and the organisation from ``SENSORSENSE_OIDC_ORG_CLAIM`` (``default`` when the
token has none, so a single-company install needs no org claim). Users only see assets of
their organisation; another organisation's asset answers 404 like an unknown one.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache

import jwt

from ...contracts.endpoints import API_PREFIX

ROLES = ("viewer", "engineer", "admin")
DEFAULT_ORG = "default"
PUBLIC_PATHS = {f"{API_PREFIX}/auth/config"}
ASSET_PATH = re.compile(rf"^{re.escape(API_PREFIX)}/assets/([^/]+)")


class Unauthorized(Exception):
    pass


class Forbidden(Exception):
    pass


@dataclass(frozen=True)
class Principal:
    subject: str
    name: str
    org: str
    role: str


@dataclass(frozen=True)
class Settings:
    issuer: str
    audience: str
    client_id: str
    jwks_url: str | None
    roles_claim: str
    org_claim: str
    algorithms: tuple[str, ...]
    scope: str


_current: ContextVar[Principal | None] = ContextVar("sensorsense_principal", default=None)


def current() -> Principal | None:
    return _current.get()


def org() -> str | None:
    """The caller's organisation, or None when auth is off (no tenancy filter)."""
    p = _current.get()
    return p.org if p else None


def settings() -> Settings | None:
    """None when auth is off. Fails closed: ``oidc`` without issuer/audience/client is an error."""
    mode = os.getenv("SENSORSENSE_AUTH", "off").strip().lower()
    if mode in ("", "off"):
        return None
    if mode != "oidc":
        raise RuntimeError(f"SENSORSENSE_AUTH must be 'off' or 'oidc', not {mode!r}")
    env = {k: os.getenv(f"SENSORSENSE_OIDC_{k}", "").strip()
           for k in ("ISSUER", "AUDIENCE", "CLIENT_ID")}
    missing = [f"SENSORSENSE_OIDC_{k}" for k, v in env.items() if not v]
    if missing:
        raise RuntimeError(f"SENSORSENSE_AUTH=oidc needs {', '.join(missing)}")
    return Settings(
        issuer=env["ISSUER"].rstrip("/"), audience=env["AUDIENCE"], client_id=env["CLIENT_ID"],
        jwks_url=os.getenv("SENSORSENSE_OIDC_JWKS_URL") or None,
        roles_claim=os.getenv("SENSORSENSE_OIDC_ROLES_CLAIM", "roles"),
        org_claim=os.getenv("SENSORSENSE_OIDC_ORG_CLAIM", "org"),
        algorithms=tuple(os.getenv("SENSORSENSE_OIDC_ALGORITHMS", "RS256").split(",")),
        scope=os.getenv("SENSORSENSE_OIDC_SCOPE", "openid profile email"))


@lru_cache(maxsize=4)
def _jwks_client(issuer: str, jwks_url: str | None) -> jwt.PyJWKClient:
    if not jwks_url:
        discovery = f"{issuer}/.well-known/openid-configuration"
        with urllib.request.urlopen(discovery, timeout=10) as r:  # noqa: S310 (https issuer)
            jwks_url = json.load(r)["jwks_uri"]
    return jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=3600)


def _signing_key(token: str, cfg: Settings):
    return _jwks_client(cfg.issuer, cfg.jwks_url).get_signing_key_from_jwt(token).key


def _claim(claims: dict, path: str):
    """Dotted claim paths reach nested claims (e.g. Keycloak ``realm_access.roles``)."""
    value = claims
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def verify(token: str, cfg: Settings) -> Principal:
    try:
        claims = jwt.decode(token, _signing_key(token, cfg), algorithms=list(cfg.algorithms),
                            audience=cfg.audience, issuer=cfg.issuer, leeway=30,
                            options={"require": ["exp", "iss", "aud", "sub"]})
    except (jwt.PyJWTError, KeyError, OSError) as e:
        raise Unauthorized(f"invalid access token: {e}") from e
    granted = _claim(claims, cfg.roles_claim) or []
    if isinstance(granted, str):
        granted = granted.split()
    roles = [r for r in ROLES if r in granted]
    if not roles:
        raise Forbidden("the token carries no SensorSense role (viewer, engineer or admin)")
    name = (claims.get("email") or claims.get("preferred_username") or claims.get("name")
            or claims["sub"])
    return Principal(subject=str(claims["sub"]), name=str(name)[:80],
                     org=str(_claim(claims, cfg.org_claim) or DEFAULT_ORG)[:64],
                     role=roles[-1])


def required_role(method: str, path: str) -> str:
    rel = path[len(API_PREFIX):]
    if (method in ("GET", "HEAD", "OPTIONS") or rel == "/research"
            or rel.endswith(("/ask", "/ask/stream"))):
        return "viewer"
    if (method == "POST" and rel == "/assets") or (
            method == "DELETE" and re.fullmatch(r"/assets/[^/]+", rel)):
        return "admin"
    return "engineer"


def allows(p: Principal, method: str, path: str) -> bool:
    return ROLES.index(p.role) >= ROLES.index(required_role(method, path))


def owns(p: Principal, asset_id: str) -> bool:
    """False only for an existing asset of another organisation (unknown ids fall through)."""
    from ...db.models import Asset
    from ...db.session import session_scope

    with session_scope() as session:
        a = session.get(Asset, asset_id)
        return a is None or a.org_id == p.org


def visible(asset_id: str) -> bool:
    p = _current.get()
    return p is None or owns(p, str(asset_id).strip().lower())
