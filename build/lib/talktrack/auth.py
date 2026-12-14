"""Authentication. Two methods, either or both: API keys (service use) and OIDC/JWT bearer tokens (people).

OIDC works with any provider that publishes a JWKS (Clerk, Auth0, Firebase Identity Platform, Okta, ...).
Provider settings come only from the environment. Only asymmetric algorithms are accepted.
"""
from dataclasses import dataclass

import jwt
from fastapi import HTTPException, Request

from . import repo
from .config import Settings

ASYMMETRIC = {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "PS384", "PS512", "EdDSA"}
ADMIN_ROLE_VALUES = {"admin", "org:admin", "owner", "org_admin"}


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    actor: str  # for the audit log, e.g. "key:tt_ab12cd34" or "user:auth0|123"
    role: str  # admin | member
    method: str  # apikey | oidc | dev
    user_key: str  # stable id used for per-user feedback

    @property
    def is_admin(self):
        return self.role == "admin"


class AuthError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


class JwtVerifier:
    def __init__(self, settings: Settings, key_resolver=None):
        self.settings = settings
        algs = [a.strip() for a in settings.oidc_algorithms.split(",") if a.strip()]
        bad = [a for a in algs if a not in ASYMMETRIC]
        if bad or not algs:
            raise RuntimeError(f"OIDC_ALGORITHMS must be asymmetric algorithms, got {algs}")
        self.algorithms = algs
        self._resolver = key_resolver  # tests pass a callable(token) -> public key
        self._jwk_client = None

    def _key(self, token):
        if self._resolver:
            return self._resolver(token)
        if self._jwk_client is None:
            self._jwk_client = jwt.PyJWKClient(self.settings.oidc_jwks_url, cache_keys=True)
        return self._jwk_client.get_signing_key_from_jwt(token).key

    def verify(self, token: str) -> dict:
        s = self.settings
        try:
            return jwt.decode(
                token, self._key(token), algorithms=self.algorithms, audience=s.oidc_audience or None,
                issuer=s.oidc_issuer or None, leeway=30,
                options={"require": ["exp", "sub"], "verify_aud": bool(s.oidc_audience), "verify_iss": bool(s.oidc_issuer)},
            )
        except jwt.PyJWTError:
            raise AuthError(401, "Invalid or expired token") from None
        except Exception:  # JWKS unreachable, malformed header, etc. Never leak details.
            raise AuthError(401, "Invalid or expired token") from None


class Authenticator:
    def __init__(self, settings: Settings, session_factory, jwt_key_resolver=None):
        self.settings = settings
        self.factory = session_factory
        self.mode = settings.effective_auth_mode
        self.verifier = JwtVerifier(settings, jwt_key_resolver) if self.mode in ("oidc", "both") else None

    def authenticate(self, request: Request) -> Principal:
        if self.mode == "off":
            return self._dev_principal()
        key = request.headers.get("x-api-key")
        auth = request.headers.get("authorization", "")
        bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not key and bearer.startswith("tt_"):
            key, bearer = bearer, ""
        if key:
            if self.mode not in ("apikey", "both"):
                raise AuthError(401, "API keys are not enabled")
            return self._by_api_key(key)
        if bearer:
            if self.verifier is None:
                raise AuthError(401, "Token authentication is not enabled")
            return self._by_token(bearer)
        raise AuthError(401, "Authentication required")

    def _dev_principal(self):
        with self.factory() as s:
            t = repo.tenant_by_slug(s, "default")
            if t is None:
                t = repo.create_tenant(s, "default", "Default tenant")
                s.commit()
            return Principal(t.id, "dev", "admin", "dev", "dev")

    def _by_api_key(self, key):
        with self.factory() as s:
            row = repo.find_api_key(s, key)
            if row is None:
                raise AuthError(401, "Invalid API key")
            p = Principal(row.tenant_id, f"key:{row.prefix}", row.role, "apikey", row.id)
            s.commit()  # records last_used_at
            return p

    def _by_token(self, token):
        claims = self.verifier.verify(token)
        org = claims.get(self.settings.oidc_tenant_claim)
        if not org or not isinstance(org, str):
            raise AuthError(403, "Token has no organization")
        raw_role = claims.get(self.settings.oidc_role_claim)
        role = "admin" if isinstance(raw_role, str) and raw_role.lower() in ADMIN_ROLE_VALUES else "member"
        with self.factory() as s:
            tenant = repo.tenant_by_org(s, org)
            if tenant is None:
                raise AuthError(403, "Organization is not provisioned")
            user = repo.upsert_user(s, tenant.id, claims["sub"], claims.get("email"), role)
            s.commit()
            return Principal(tenant.id, f"user:{claims['sub']}", role, "oidc", user.id)


def http_error(e: AuthError):
    headers = {"WWW-Authenticate": "Bearer"} if e.status == 401 else None
    return HTTPException(status_code=e.status, detail=e.message, headers=headers)
