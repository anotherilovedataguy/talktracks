import time

import jwt
import pytest

from talktrack import models as m
from talktrack import repo
from talktrack.auth import JwtVerifier
from talktrack.config import Settings
from talktrack.db import session_scope


def test_no_credentials_is_401(env):
    r = env.client.get("/api/runs")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    assert env.client.post("/api/run", json={}).status_code == 401


def test_bad_and_malformed_keys_are_401(env):
    for key in ("tt_deadbeef_wrong", "garbage", "tt_", "tt_deadbeef"):
        assert env.client.get("/api/runs", headers={"X-API-Key": key}).status_code == 401


def test_key_is_stored_hashed_and_valid_key_works(env):
    key = env.keys[("acme", "admin")]
    with session_scope(env.factory) as s:
        rows = repo.list_api_keys(s, env.acme)
        assert all(key not in (r.key_hash, r.prefix, r.name) and len(r.key_hash) == 64 for r in rows)
        assert any(r.key_hash != key for r in rows)
    assert env.client.get("/api/me", headers={"X-API-Key": key}).json()["tenant"]["slug"] == "acme"
    assert env.client.get("/api/me", headers={"Authorization": f"Bearer {key}"}).status_code == 200


def test_tampered_key_secret_rejected(env):
    key = env.keys[("acme", "admin")]
    assert env.client.get("/api/me", headers={"X-API-Key": key[:-1] + ("A" if key[-1] != "A" else "B")}).status_code == 401


def test_revoked_key_stops_working(env):
    h = env.h("acme")
    created = env.client.post("/api/admin/api-keys", json={"name": "ci", "role": "member"}, headers=h).json()
    assert created["key"].startswith("tt_")
    new = {"X-API-Key": created["key"]}
    assert env.client.get("/api/me", headers=new).status_code == 200
    assert env.client.delete(f"/api/admin/api-keys/{created['id']}", headers=h).status_code == 200
    assert env.client.get("/api/me", headers=new).status_code == 401
    listed = env.client.get("/api/admin/api-keys", headers=h).json()
    assert all("key" not in k for k in listed)


def test_member_cannot_do_admin_things(env):
    mem = env.h("acme", "member")
    assert env.client.post("/api/run", json={}, headers=mem).status_code == 200
    assert env.client.put("/api/tenant-config", json={}, headers=mem).status_code == 403
    assert env.client.get("/api/audit", headers=mem).status_code == 403
    assert env.client.post("/api/admin/kill-switch", json={"enabled": True}, headers=mem).status_code == 403
    assert env.client.post("/api/admin/api-keys", json={"name": "x"}, headers=mem).status_code == 403
    assert env.client.get("/api/billing", headers=mem).status_code == 403


# ---------------------------------------------------------------- OIDC
def bearer(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_valid_token_maps_org_role_and_creates_user(env):
    r = env.client.get("/api/me", headers=bearer(env.token(role="admin")))
    assert r.status_code == 200 and r.json()["tenant"]["slug"] == "acme" and r.json()["role"] == "admin"
    r = env.client.get("/api/me", headers=bearer(env.token(role="org:member", sub="u2")))
    assert r.json()["role"] == "member"
    with session_scope(env.factory) as s:
        assert s.query(m.User).filter_by(tenant_id=env.acme).count() == 2


def test_token_org_selects_tenant(env):
    r = env.client.get("/api/me", headers=bearer(env.token(org="org_globex")))
    assert r.json()["tenant"]["slug"] == "globex"


@pytest.mark.parametrize("over,status", [
    ({"exp": int(time.time()) - 3600}, 401),
    ({"aud": "someone-else"}, 401),
    ({"iss": "https://evil.test/"}, 401),
    ({"org_id": None}, 403),
    ({"org_id": "org_unknown"}, 403),
    ({"exp": None}, 401),
])
def test_bad_tokens_rejected(env, over, status):
    assert env.client.get("/api/me", headers=bearer(env.token(**over))).status_code == status


def test_token_signed_by_wrong_key_rejected(env, rsa_keys):
    other = jwt.encode({"iss": "https://idp.example.test/", "aud": "talktrack-api", "sub": "x", "org_id": "org_acme",
                        "exp": int(time.time()) + 60}, rsa_keys[1], algorithm="RS256")
    assert env.client.get("/api/me", headers=bearer(other)).status_code == 401


def test_alg_none_and_hs256_tokens_rejected(env):
    claims = {"iss": "https://idp.example.test/", "aud": "talktrack-api", "sub": "x", "org_id": "org_acme",
              "exp": int(time.time()) + 60}
    none_tok = jwt.encode(claims, None, algorithm="none")
    hs = jwt.encode(claims, "secret" * 8, algorithm="HS256")
    for tok in (none_tok, hs, "not.a.jwt"):
        assert env.client.get("/api/me", headers=bearer(tok)).status_code == 401


def test_symmetric_algorithms_cannot_be_configured():
    with pytest.raises(RuntimeError):
        JwtVerifier(Settings(oidc_algorithms="HS256"))
    with pytest.raises(RuntimeError):
        JwtVerifier(Settings(oidc_algorithms="none"))


def test_apikey_only_mode_ignores_tokens(make_env):
    e = make_env(auth_mode="apikey")
    assert e.client.get("/api/me", headers=bearer(e.token())).status_code == 401
    assert e.client.get("/api/me", headers=e.h("acme")).status_code == 200


def test_oidc_only_mode_rejects_keys(make_env):
    e = make_env(auth_mode="oidc")
    assert e.client.get("/api/me", headers=e.h("acme")).status_code == 401
    assert e.client.get("/api/me", headers=bearer(e.token())).status_code == 200


# ---------------------------------------------------------------- unsafe production config
@pytest.mark.parametrize("kw", [
    dict(env="production", auth_mode="off", database_url="postgresql://x"),
    dict(env="production", database_url="sqlite:///x.db"),
    dict(env="production", database_url="postgresql://x", billing_enforced="0"),
    dict(env="production", database_url="postgresql://x"),  # OIDC settings missing
])
def test_unsafe_production_config_refused(kw):
    with pytest.raises(RuntimeError):
        Settings(**kw).validate()


def test_safe_production_config_accepted():
    Settings(env="production", database_url="postgresql://x", oidc_issuer="i", oidc_audience="a",
             oidc_jwks_url="https://j").validate()


def test_dev_mode_defaults_to_no_auth_and_one_default_tenant(tmp_path):
    from fastapi.testclient import TestClient

    from talktrack.api import create_app

    c = TestClient(create_app(Settings(output_dir=str(tmp_path))))
    me = c.get("/api/me").json()
    assert me["tenant"]["slug"] == "default" and me["role"] == "admin" and me["method"] == "dev"
