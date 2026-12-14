import json
import logging

import pytest

from talktrack import llm, repo
from talktrack.db import session_scope
from talktrack.llm import Budget, BudgetExceeded


def run(e, slug="acme", **body):
    return e.client.post("/api/run", json=body, headers=e.h(slug))


# ---------------------------------------------------------------- kill switch
def test_global_kill_switch_blocks_and_is_audited(make_env):
    e = make_env(kill_switch=True)
    r = run(e)
    assert r.status_code == 200 and r.json()["status"] == "disabled"
    assert e.client.get("/api/runs", headers=e.h("acme")).json() == []
    assert any(a["action"] == "run.blocked_kill_switch" for a in e.client.get("/api/audit", headers=e.h("acme")).json())


def test_tenant_kill_switch_only_affects_that_tenant(env):
    assert env.client.post("/api/admin/kill-switch", json={"enabled": True}, headers=env.h("acme")).json() == {"kill_switch": True}
    assert run(env).json()["status"] == "disabled"
    assert run(env, "globex").json()["status"] == "ok"
    env.client.post("/api/admin/kill-switch", json={"enabled": False}, headers=env.h("acme"))
    assert run(env).json()["status"] == "ok"
    actions = [a["action"] for a in env.client.get("/api/audit", headers=env.h("acme")).json()]
    assert actions.count("tenant.kill_switch") == 2


# ---------------------------------------------------------------- run stamping & fallback
def test_run_is_stamped_and_tamper_falls_back(env):
    res = run(env, tamper=True).json()
    m = res["meta"]
    assert {"run_id", "snapshot_id", "playbook_version", "writer", "model"} <= set(m)
    assert res["stats"]["fallback"] >= 1
    assert res["cost"]["capped_items"] == 0


# ---------------------------------------------------------------- cost caps
def test_budget_unit():
    b = Budget(2, 100)
    b.start_item()
    b.start_item()
    with pytest.raises(BudgetExceeded):
        b.start_item()
    b2 = Budget(5, 100)
    b2.charge(60)
    with pytest.raises(BudgetExceeded):
        b2.charge(60)
    b2.record(actual=10, estimated=60)
    assert b2.tokens == 10
    b2.charge(80)


def test_tenant_item_cap_forces_fallback_not_failure(env):
    with session_scope(env.factory) as s:
        repo.get_tenant(s, env.acme).max_items_per_run = 2
    res = run(env).json()
    assert res["status"] == "ok"
    assert res["cost"]["items_drafted"] == 2 and res["cost"]["capped_items"] > 0
    assert res["stats"]["fallback"] >= res["cost"]["capped_items"]
    # the other tenant is not capped
    other = run(env, "globex").json()
    assert other["cost"]["capped_items"] == 0 and other["stats"]["fallback"] == 0


def test_capped_items_still_show_verified_data_points(env):
    with session_scope(env.factory) as s:
        repo.get_tenant(s, env.acme).max_items_per_run = 0
    res = run(env).json()
    items = res["tsm_items"] + res["store_items"]
    assert items and all(i["status"] == "fallback" for i in items)
    assert all(i["data_points"] and not i["claims"] for i in items)


class FakeUsage:
    prompt_token_count, candidates_token_count = 500, 200


class FakeResp:
    usage_metadata = FakeUsage()

    def __init__(self, text):
        self.text = text


def test_gemini_token_cap_blocks_call_before_it_is_made(make_env, monkeypatch):
    e = make_env(max_output_tokens_per_item=1500)
    with session_scope(e.factory) as s:
        repo.get_tenant(s, e.acme).max_tokens_per_run = 100  # smaller than any single worst-case call
    calls = []
    monkeypatch.setattr(llm.GeminiWriter, "_generate", lambda self, prompt: calls.append(prompt) or FakeResp("{}"))
    res = run(e, writer="gemini").json()
    assert calls == []  # never reached the model
    assert res["cost"]["capped_items"] > 0 and res["stats"]["verified"] == 0


def test_gemini_usage_reconciles_and_bad_json_falls_back(make_env, monkeypatch):
    e = make_env()
    monkeypatch.setattr(llm.GeminiWriter, "_generate", lambda self, prompt: FakeResp("not json"))
    res = run(e, writer="gemini").json()
    assert res["status"] == "ok" and res["stats"]["verified"] == 0 and res["stats"]["fallback"] > 0
    assert res["meta"]["writer"] == "gemini"


# ---------------------------------------------------------------- feedback
def first_item_id(e, slug="acme"):
    res = run(e, slug).json()
    return (res["tsm_items"] + res["store_items"])[0]["id"]


def test_feedback_upsert_and_summary(env):
    iid = first_item_id(env)
    h = env.h("acme")
    assert env.client.post(f"/api/items/{iid}/feedback", json={"rating": "used", "note": "good"}, headers=h).status_code == 200
    env.client.post(f"/api/items/{iid}/feedback", json={"rating": "wrong", "note": "number off"}, headers=h)
    env.client.post(f"/api/items/{iid}/feedback", json={"rating": "already_knew"}, headers=env.h("acme", "member"))
    summ = env.client.get("/api/feedback/summary", headers=h).json()
    assert json.dumps(summ).count("wrong") >= 1
    item = env.client.get(f"/api/items/{iid}", headers=h).json()
    assert {f["rating"] for f in item["feedback"]} == {"wrong", "already_knew"} and len(item["feedback"]) == 2


@pytest.mark.parametrize("body", [{"rating": "love"}, {}, {"rating": "used", "note": "x" * 1001}])
def test_feedback_validation(env, body):
    iid = first_item_id(env)
    assert env.client.post(f"/api/items/{iid}/feedback", json=body, headers=env.h("acme")).status_code == 422


def test_feedback_on_unknown_item_404(env):
    assert env.client.post("/api/items/nope/feedback", json={"rating": "used"}, headers=env.h("acme")).status_code == 404


# ---------------------------------------------------------------- run history & report
def test_history_detail_and_report_download(env):
    run(env)
    run(env, scenario="stale")
    h = env.h("acme")
    runs = env.client.get("/api/runs", headers=h).json()
    assert len(runs) == 2
    detail = env.client.get(f"/api/runs/{runs[0]['id']}", headers=h)
    assert detail.status_code == 200
    rep = env.client.get(f"/api/runs/{runs[0]['id']}/report.md", headers=h)
    assert rep.status_code == 200 and "attachment" in rep.headers["content-disposition"] and rep.text.startswith("#")
    assert env.client.get("/api/runs/unknown", headers=h).status_code == 404


# ---------------------------------------------------------------- platform behaviour
def test_request_id_generated_and_echoed(env):
    r = env.client.get("/healthz")
    assert len(r.headers["x-request-id"]) >= 16
    assert env.client.get("/healthz", headers={"X-Request-ID": "abc-12345"}).headers["x-request-id"] == "abc-12345"
    assert env.client.get("/healthz", headers={"X-Request-ID": "bad id\t<x>"}).headers["x-request-id"] != "bad id\t<x>"


def test_health_and_ready(env, monkeypatch):
    assert env.client.get("/healthz").json() ["ok"] is True
    assert env.client.get("/readyz").status_code == 200
    from talktrack import api as api_mod

    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(api_mod, "text", boom)
    r = env.client.get("/readyz")
    assert r.status_code == 503 and "db down" not in r.text


def test_security_headers(env):
    r = env.client.get("/")
    assert "default-src" in r.headers["content-security-policy"] and "'unsafe-inline'" not in r.headers["content-security-policy"].split("script-src")[-1].split(";")[0]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"].upper() in ("DENY", "SAMEORIGIN")
    assert env.client.get("/api/me", headers=env.h("acme")).headers["cache-control"] == "no-store"


def test_rate_limit_429_with_retry_after(make_env):
    e = make_env(rate_limit_per_min=5, run_rate_limit_per_min=2)
    codes = [e.client.get("/api/me", headers=e.h("acme")).status_code for _ in range(7)]
    assert codes[:5] == [200] * 5 and 429 in codes[5:]
    r = e.client.get("/api/me", headers=e.h("acme"))
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1


def test_run_endpoint_has_stricter_limit(make_env):
    e = make_env(rate_limit_per_min=100, run_rate_limit_per_min=2)
    codes = [run(e).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_access_log_has_request_id_and_no_secrets(env, caplog):
    key = env.keys[("acme", "admin")]
    with caplog.at_level(logging.INFO, logger="talktrack.api"):
        env.client.get("/api/me", headers={"X-API-Key": key})
    recs = [r for r in caplog.records if r.getMessage() == "request"]
    assert recs and recs[-1].fields["path"] == "/api/me" and recs[-1].fields["status"] == 200
    assert key not in caplog.text


def test_json_formatter_unit():
    from talktrack.observability import JsonFormatter
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "hello %s", ("w",), None)
    d = json.loads(JsonFormatter().format(rec))
    assert d["message"] == "hello w" and d["severity"] == "INFO"


def test_rotating_bad_credentials_still_hits_ip_limit(make_env):
    e = make_env(rate_limit_per_min=2)  # ip bucket = 10
    codes = [e.client.get("/api/me", headers={"X-API-Key": f"tt_deadbeef_{i}"}).status_code for i in range(14)]
    assert 429 in codes


def test_stored_run_keeps_item_ids_so_history_can_take_feedback(env):
    run(env)
    h = env.h("acme")
    latest = env.client.get("/api/latest", headers=h).json()
    hist = env.client.get(f"/api/runs/{env.client.get('/api/runs', headers=h).json()[0]['id']}", headers=h).json()
    for res in (latest, hist):
        items = res["tsm_items"] + res["store_items"]
        assert res["db_id"] and items and all(i.get("id") for i in items)
        assert env.client.post(f"/api/items/{items[0]['id']}/feedback", json={"rating": "used"}, headers=h).status_code == 200


def test_dashboard_assets_have_no_inline_script_or_neon(env):
    import re
    html = env.client.get("/").text
    assert not re.search(r"<script(?![^>]*\bsrc=)", html) and "onclick=" not in html
    js = env.client.get("/static/app.js").text
    assert "/feedback" in js and "/api/runs" in js and "sessionStorage" in js and "localStorage" not in js
    css = env.client.get("/static/styles.css").text
    assert "text-shadow" not in css and "drop-shadow" not in css
