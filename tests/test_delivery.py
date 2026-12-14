import pytest

from talktrack import delivery, pipeline, repo
from talktrack.cli import scheduled_run
from talktrack.config import Settings
from talktrack.db import session_scope
from talktrack.delivery import DeliveryError, EmailDeliverer, SlackWebhookDeliverer, StubDeliverer


@pytest.fixture
def result():
    return pipeline.run(Settings(), "normal", None, True)  # tamper → at least one fallback item


class T:
    slug = "acme"
    delivery = {"slack_webhook": "https://hooks.slack.com/services/T/B/x", "emails": ["a@example.test"]}


def test_summary_excludes_unverified_items(result):
    assert result["stats"]["fallback"] >= 1
    rows = delivery.summarize(result)
    verified = [i for i in result["tsm_items"] + result["store_items"] if i["status"] == "verified"]
    assert len(rows) == len(verified) and all(r["evidence"] and r["lines"] for r in rows)
    text = delivery.format_text(result)
    assert "failed verification and were not sent" in text


def test_stub_records_without_sending(result):
    d = StubDeliverer()
    assert d.send(T, result)["delivered"] and d.sent[0]["tenant"] == "acme"


def test_slack_uses_injected_post_and_validates_url(result):
    calls = []
    d = SlackWebhookDeliverer(lambda url, body: calls.append((url, body)) or 200)
    assert d.send(T, result)["status"] == 200 and calls[0][0].startswith("https://hooks.slack.com/")

    class Bad:
        slug, delivery = "x", {"slack_webhook": "http://169.254.169.254/latest"}
    with pytest.raises(DeliveryError):
        d.send(Bad, result)
    assert len(calls) == 1

    class NoHook:
        slug, delivery = "x", {}
    assert d.send(NoHook, result)["delivered"] is False


@pytest.mark.parametrize("url", ["http://hooks.slack.com/x", "https://evil.test/x", "https://hooks.slack.com.evil.test/x",
                                 "file:///etc/passwd", "https://127.0.0.1/x", "https://localhost/x"])
def test_ssrf_urls_rejected(url):
    with pytest.raises(DeliveryError):
        delivery.validate_webhook_url(url)


def test_email_uses_injected_sender(result):
    sent = []
    EmailDeliverer(lambda to, subj, body: sent.append((to, subj))).send(T, result)
    assert sent[0][0] == ["a@example.test"]


def test_failing_channel_does_not_block_others(result):
    def boom(*a):
        raise RuntimeError("smtp down")
    stub = StubDeliverer()
    out = delivery.deliver_all([EmailDeliverer(boom), stub], T, result, enabled=True)
    assert out[0]["delivered"] is False and out[1]["delivered"] is True


def test_disabled_or_not_ok_never_sends(result):
    stub = StubDeliverer()
    assert delivery.deliver_all([stub], T, result, enabled=False)[0]["delivered"] is False
    assert delivery.deliver_all([stub], T, {"status": "disabled"}, enabled=True)[0]["delivered"] is False
    assert stub.sent == []


# ---------------------------------------------------------------- scheduled job
def test_scheduled_run_covers_tenants_and_isolates_failures(env):
    with session_scope(env.factory) as s:
        repo.get_tenant(s, env.globex).kill_switch = True
        repo.get_tenant(s, env.acme).delivery = T.delivery
    stub = StubDeliverer()
    out = {r["tenant"]: r for r in scheduled_run(env.settings, env.factory, [stub])}
    assert out["acme"]["status"] == "ok" and out["globex"]["status"] == "disabled"
    assert stub.sent == []  # DELIVERY_ENABLED is off by default
    assert len(env.client.get("/api/runs", headers=env.h("acme")).json()) == 1
    assert env.client.get("/api/runs", headers=env.h("globex")).json() == []


def test_scheduled_run_delivers_only_when_enabled_and_reports_denied(make_env):
    e = make_env(delivery_enabled=True, billing_enforced="1")
    stub = StubDeliverer()
    out = scheduled_run(e.settings, e.factory, [stub])
    assert {r["status"] for r in out} == {"denied"} and stub.sent == []
    e2 = make_env(delivery_enabled=True)
    stub2 = StubDeliverer()
    scheduled_run(e2.settings, e2.factory, [stub2])
    assert {x["tenant"] for x in stub2.sent} == {"acme", "globex"}
