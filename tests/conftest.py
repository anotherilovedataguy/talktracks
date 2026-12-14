import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from talktrack import repo
from talktrack.api import create_app
from talktrack.config import Settings
from talktrack.db import session_scope

ISS, AUD = "https://idp.example.test/", "talktrack-api"


@pytest.fixture(scope="session")
def rsa_keys():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048), rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_settings(tmp_path, **kw):
    base = dict(data_source="synthetic", output_dir=str(tmp_path), auth_mode="both", oidc_issuer=ISS,
                oidc_audience=AUD, oidc_jwks_url="https://idp.example.test/jwks", billing_enforced="0",
                rate_limit_per_min=1000, run_rate_limit_per_min=1000)
    base.update(kw)
    return Settings(**base)


class Env:
    """An app with two tenants, each with an admin and a member API key."""

    def __init__(self, tmp_path, rsa_keys, stripe_gateway=None, **kw):
        self.settings = make_settings(tmp_path, **kw)
        self.rsa = rsa_keys[0]
        self.app = create_app(self.settings, jwt_key_resolver=lambda tok: self.rsa.public_key(),
                              stripe_gateway=stripe_gateway)
        self.client = TestClient(self.app)
        self.factory = self.app.state.factory
        self.keys = {}
        with session_scope(self.factory) as s:
            for slug, org in (("acme", "org_acme"), ("globex", "org_globex")):
                t = repo.create_tenant(s, slug, slug.title(), org)
                setattr(self, slug, t.id)
                for role in ("admin", "member"):
                    self.keys[(slug, role)] = repo.create_api_key(s, t.id, f"{slug}-{role}", role)[1]

    def h(self, slug, role="admin"):
        return {"X-API-Key": self.keys[(slug, role)]}

    def token(self, org="org_acme", role="admin", sub="user-1", **over):
        claims = {"iss": ISS, "aud": AUD, "sub": sub, "org_id": org, "role": role, "email": f"{sub}@example.test",
                  "exp": int(time.time()) + 600, "iat": int(time.time())}
        claims.update(over)
        return jwt.encode({k: v for k, v in claims.items() if v is not None}, self.rsa, algorithm="RS256")


@pytest.fixture
def env(tmp_path, rsa_keys):
    return Env(tmp_path, rsa_keys)


@pytest.fixture
def make_env(tmp_path, rsa_keys):
    def _make(**kw):
        return Env(tmp_path, rsa_keys, **kw)
    return _make
