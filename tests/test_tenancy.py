import inspect

import pytest

from talktrack import repo


def run(env, slug="acme", **body):
    r = env.client.post("/api/run", json=body, headers=env.h(slug))
    assert r.status_code == 200, r.text
    return r.json()


def test_tenant_b_cannot_see_tenant_a_data(env):
    res = run(env)
    pk, item_id = res["db_id"], res["tsm_items"][0]["id"]
    env.client.post(f"/api/items/{item_id}/feedback", json={"rating": "used"}, headers=env.h("acme"))
    env.client.put("/api/tenant-config", json={"thresholds": {"visit_weeks": 9}}, headers=env.h("acme"))
    b = env.h("globex")
    assert env.client.get("/api/runs", headers=b).json() == []
    assert env.client.get(f"/api/runs/{pk}", headers=b).status_code == 404
    assert env.client.get(f"/api/runs/{pk}/report.md", headers=b).status_code == 404
    assert env.client.get("/api/latest", headers=b).status_code == 404
    assert env.client.get("/api/latest/report.md", headers=b).status_code == 404
    assert env.client.get(f"/api/items/{item_id}", headers=b).status_code == 404
    assert env.client.post(f"/api/items/{item_id}/feedback", json={"rating": "wrong"}, headers=b).status_code == 404
    assert env.client.get("/api/feedback/summary", headers=b).json()["total"] == 0
    assert env.client.get("/api/tenant-config", headers=b).json() == {"version": 0, "thresholds": {}, "playbook_overrides": {}}
    assert env.client.get("/api/audit", headers=b).json() == []
    # and tenant A still sees all of it
    assert env.client.get(f"/api/runs/{pk}", headers=env.h("acme")).status_code == 200
    assert env.client.get("/api/feedback/summary", headers=env.h("acme")).json()["counts"]["used"] == 1


def test_repo_functions_take_tenant_id_first():
    """Guard: any new data-access function must be tenant-scoped, unless it is one of the auth lookups."""
    global_ok = {"find_api_key", "tenant_by_slug", "tenant_by_org", "list_tenants", "create_tenant", "get_tenant",
                 "subscription_by_customer"}
    for name, fn in inspect.getmembers(repo, inspect.isfunction):
        if name.startswith("_") or fn.__module__ != repo.__name__ or name in global_ok:
            continue
        params = list(inspect.signature(fn).parameters)
        assert params[:2] == ["s", "tenant_id"], f"{name} must take (s, tenant_id, ...)"


def test_other_tenants_key_cannot_be_revoked_by_id(env):
    keys = env.client.get("/api/admin/api-keys", headers=env.h("acme")).json()
    r = env.client.delete(f"/api/admin/api-keys/{keys[0]['id']}", headers=env.h("globex"))
    assert r.status_code == 404
    assert env.client.get("/api/me", headers=env.h("acme")).status_code == 200


def test_config_overrides_change_output_for_one_tenant_only(env):
    base = run(env)
    assert any(i["kind"] == "sales" for i in base["insights"])
    r = env.client.put("/api/tenant-config", headers=env.h("acme"), json={
        "thresholds": {"sales_drop_pct": -50},
        "playbook_overrides": {"unavail": {"ask": ["Custom question for Acme?"], "offer": "Custom offer."}}})
    assert r.status_code == 200 and r.json()["version"] == 1
    acme, globex = run(env), run(env, "globex")
    assert not any(i["kind"] == "sales" for i in acme["insights"])
    assert any(i["kind"] == "sales" for i in globex["insights"])
    text = acme["markdown"]
    assert "Custom question for Acme?" in text and "Custom offer." in text
    assert "Custom question for Acme?" not in globex["markdown"]
    assert acme["meta"]["playbook_version"].endswith("+t1") and "+t" not in globex["meta"]["playbook_version"]


def test_config_versions_are_append_only(env):
    h = env.h("acme")
    env.client.put("/api/tenant-config", json={"thresholds": {"visit_weeks": 8}}, headers=h)
    env.client.put("/api/tenant-config", json={"thresholds": {"visit_weeks": 10}}, headers=h)
    assert env.client.get("/api/tenant-config", headers=h).json()["version"] == 2
    audit = env.client.get("/api/audit", headers=h).json()
    assert [a["target"] for a in audit if a["action"] == "config.update"] == ["v2", "v1"]


@pytest.mark.parametrize("body", [
    {"thresholds": {"nope": 1}},
    {"thresholds": {"visit_weeks": 0}},
    {"thresholds": {"visit_weeks": True}},
    {"thresholds": {"sales_drop_pct": 10}},
    {"playbook_overrides": {"newtype": {"offer": "x"}}},
    {"playbook_overrides": {"unavail": {"offer": "x" * 400}}},
    {"playbook_overrides": {"unavail": {"ask": ["q"] * 7}}},
    {"playbook_overrides": {"unavail": {"secret": "x"}}},
    {"playbook_overrides": {"unavail": {"offer": ""}}},
])
def test_invalid_config_rejected(env, body):
    r = env.client.put("/api/tenant-config", json=body, headers=env.h("acme"))
    assert r.status_code == 422
    assert env.client.get("/api/tenant-config", headers=env.h("acme")).json()["version"] == 0
