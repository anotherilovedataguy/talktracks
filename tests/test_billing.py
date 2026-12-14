import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from talktrack import billing, repo
from talktrack.billing import BillingConfigError, SignatureError, StripeGateway, check_entitlement, verify_signature
from talktrack.config import Settings
from talktrack.db import session_scope

SECRET = "whsec_test_secret"


class FakeGateway:
    def __init__(self):
        self.customers, self.sessions = [], []

    def create_customer(self, tenant_id, name):
        self.customers.append((tenant_id, name))
        return f"cus_{tenant_id[:6]}"

    def create_checkout_session(self, customer_id, tenant_id, seats, success_url, cancel_url):
        self.sessions.append((customer_id, tenant_id, seats))
        return {"id": "cs_test_1", "url": "https://checkout.example.test/cs_test_1"}


def sign(payload: bytes, secret=SECRET, t=None):
    t = str(int(time.time()) if t is None else t)
    sig = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={t},v1={sig}"


@pytest.fixture
def benv(make_env):
    gw = FakeGateway()
    e = make_env(billing_enforced="1", stripe_webhook_secret=SECRET, stripe_price_id_seat="price_test_x", stripe_secret_key="sk_test_x",
                 stripe_gateway=gw)
    e.gw = gw
    return e


def post_event(e, event, **kw):
    body = json.dumps(event).encode()
    hdr = kw.pop("sig", None) or sign(body)
    return e.client.post("/api/billing/webhook", content=body, headers={"stripe-signature": hdr})


def sub_event(e, eid, status="active", created=None, typ="customer.subscription.updated", qty=5, cust="cus_1"):
    return {"id": eid, "type": typ, "created": created or int(time.time()),
            "data": {"object": {"id": "sub_1", "customer": cust, "status": status,
                                "metadata": {"tenant_id": e.acme}, "items": {"data": [{"quantity": qty}]},
                                "current_period_end": int(time.time()) + 86400}}}


# ---------------------------------------------------------------- signature
def test_signature_valid_and_tamper_cases():
    p = b'{"a":1}'
    verify_signature(p, sign(p), SECRET)
    with pytest.raises(SignatureError):
        verify_signature(p + b" ", sign(p), SECRET)
    with pytest.raises(SignatureError):
        verify_signature(p, sign(p, secret="other"), SECRET)
    with pytest.raises(SignatureError):
        verify_signature(p, sign(p, t=int(time.time()) - 3600), SECRET)
    with pytest.raises(SignatureError):
        verify_signature(p, "garbage", SECRET)
    with pytest.raises(SignatureError):
        verify_signature(p, sign(p), "")


def test_webhook_rejects_bad_signature(benv):
    ev = sub_event(benv, "evt_1")
    assert post_event(benv, ev, sig="t=1,v1=abc").status_code == 400
    assert post_event(benv, ev, sig=sign(b"other")).status_code == 400
    assert benv.client.post("/api/billing/webhook", content=b"{}").status_code == 400
    assert benv.client.get("/api/billing", headers=benv.h("acme")).json()["status"] == "none"


# ---------------------------------------------------------------- entitlement gate
def test_run_blocked_without_subscription_then_allowed_when_active(benv):
    r = benv.client.post("/api/run", json={}, headers=benv.h("acme"))
    assert r.status_code == 402
    assert post_event(benv, sub_event(benv, "evt_a")).json()["outcome"] == "applied"
    b = benv.client.get("/api/billing", headers=benv.h("acme")).json()
    assert b["status"] == "active" and b["seats"] == 5 and b["entitled"]
    assert benv.client.post("/api/run", json={}, headers=benv.h("acme")).status_code == 200
    # other tenant is still not entitled
    assert benv.client.post("/api/run", json={}, headers=benv.h("globex")).status_code == 402


def test_denied_run_is_audited(benv):
    benv.client.post("/api/run", json={}, headers=benv.h("acme"))
    log = benv.client.get("/api/audit", headers=benv.h("acme")).json()
    assert any("denied" in a["action"] for a in log)


def test_canceled_subscription_blocks_again(benv):
    post_event(benv, sub_event(benv, "evt_1", created=1000))
    post_event(benv, sub_event(benv, "evt_2", typ="customer.subscription.deleted", created=2000))
    assert benv.client.post("/api/run", json={}, headers=benv.h("acme")).status_code == 402


def test_past_due_grace_window(benv):
    post_event(benv, sub_event(benv, "evt_1", status="past_due"))
    assert benv.client.post("/api/run", json={}, headers=benv.h("acme")).status_code == 200  # inside grace
    with session_scope(benv.factory) as s:
        repo.get_subscription(s, benv.acme).past_due_since = datetime.now(timezone.utc) - timedelta(days=30)
    assert benv.client.post("/api/run", json={}, headers=benv.h("acme")).status_code == 402


def test_check_entitlement_unit():
    from talktrack import models as m
    now = datetime.now(timezone.utc)
    assert check_entitlement(m.Subscription(status="trialing"), 7)[0]
    assert not check_entitlement(m.Subscription(status="none"), 7)[0]
    assert check_entitlement(m.Subscription(status="past_due", past_due_since=now - timedelta(days=3)), 7)[0]
    assert not check_entitlement(m.Subscription(status="past_due", past_due_since=now - timedelta(days=9)), 7)[0]
    assert not check_entitlement(m.Subscription(status="past_due", past_due_since=now - timedelta(days=3)), 0, now=now + timedelta(days=1))[0]
    assert not check_entitlement(m.Subscription(status="unpaid"), 7)[0]


def test_enforcement_off_by_default_in_dev(make_env):
    e = make_env(billing_enforced="0")
    assert e.client.post("/api/run", json={}, headers=e.h("acme")).status_code == 200


# ---------------------------------------------------------------- idempotency & ordering
def test_duplicate_event_not_applied_twice(benv):
    ev = sub_event(benv, "evt_dup", qty=3)
    assert post_event(benv, ev).json()["outcome"] == "applied"
    ev2 = sub_event(benv, "evt_dup", qty=99)
    assert post_event(benv, ev2).json()["outcome"] == "duplicate"
    assert benv.client.get("/api/billing", headers=benv.h("acme")).json()["seats"] == 3


def test_out_of_order_older_event_ignored(benv):
    now = int(time.time())
    post_event(benv, sub_event(benv, "evt_new", status="active", created=now, qty=7))
    r = post_event(benv, sub_event(benv, "evt_old", status="canceled", created=now - 500, qty=1))
    assert r.json()["outcome"] == "ignored"
    b = benv.client.get("/api/billing", headers=benv.h("acme")).json()
    assert b["status"] == "active" and b["seats"] == 7


def test_unmatched_and_unknown_events(benv):
    ev = sub_event(benv, "evt_u", cust="cus_nobody")
    ev["data"]["object"]["metadata"] = {}
    assert post_event(benv, ev).json()["outcome"] == "unmatched"
    assert post_event(benv, {"id": "evt_x", "type": "charge.refunded", "data": {"object": {}}}).json()["outcome"] == "ignored"


def test_checkout_completed_links_customer_and_payment_failed_starts_grace(benv):
    ev = {"id": "evt_c", "type": "checkout.session.completed", "created": int(time.time()),
          "data": {"object": {"customer": "cus_77", "client_reference_id": benv.acme, "subscription": "sub_77"}}}
    assert post_event(benv, ev).json()["outcome"] == "applied"
    post_event(benv, sub_event(benv, "evt_s", cust="cus_77"))
    pf = {"id": "evt_f", "type": "invoice.payment_failed", "data": {"object": {"customer": "cus_77"}}}
    assert post_event(benv, pf).json()["outcome"] == "applied"
    b = benv.client.get("/api/billing", headers=benv.h("acme")).json()
    assert b["status"] == "past_due" and b["entitled"] and "grace" in b["reason"]


# ---------------------------------------------------------------- checkout endpoint
def test_checkout_creates_customer_once_and_session(benv):
    r = benv.client.post("/api/billing/checkout", json={"seats": 12}, headers=benv.h("acme"))
    assert r.status_code == 200 and r.json()["url"].startswith("https://checkout.example.test")
    benv.client.post("/api/billing/checkout", json={"seats": 3}, headers=benv.h("acme"))
    assert len(benv.gw.customers) == 1 and benv.gw.sessions[-1][2] == 3
    assert benv.client.post("/api/billing/checkout", json={"seats": 0}, headers=benv.h("acme")).status_code == 422
    assert benv.client.post("/api/billing/checkout", json={"seats": 2}, headers=benv.h("acme", "member")).status_code == 403


def test_checkout_without_stripe_config_is_503(make_env):
    e = make_env()
    assert e.client.post("/api/billing/checkout", json={"seats": 2}, headers=e.h("acme")).status_code == 503


# ---------------------------------------------------------------- gateway guards (no network)
def test_gateway_key_guards():
    with pytest.raises(BillingConfigError):
        StripeGateway(Settings())
    with pytest.raises(BillingConfigError):
        StripeGateway(Settings(stripe_secret_key="sk_live_abc"))
    with pytest.raises(BillingConfigError):
        StripeGateway(Settings(stripe_secret_key="nonsense"))
    StripeGateway(Settings(stripe_secret_key="sk_test_abc"))
    StripeGateway(Settings(stripe_secret_key="sk_live_abc", stripe_allow_live=True))


def test_gateway_requires_price_id_from_env(monkeypatch):
    gw = StripeGateway(Settings(stripe_secret_key="sk_test_abc"))
    monkeypatch.setattr(gw, "_stripe", lambda: pytest.fail("must not reach Stripe"))
    with pytest.raises(BillingConfigError):
        gw.create_checkout_session("cus", "t", 1, "u", "u")


def test_gateway_passes_price_and_seats_to_stripe(monkeypatch):
    seen = {}

    class Sess:
        id, url = "cs_1", "https://x"

    class Fake:
        class checkout:
            class Session:
                @staticmethod
                def create(**kw):
                    seen.update(kw)
                    return Sess

    gw = StripeGateway(Settings(stripe_secret_key="sk_test_abc", stripe_price_id_seat="price_env"))
    monkeypatch.setattr(gw, "_stripe", lambda: Fake)
    gw.create_checkout_session("cus_1", "tid", 4, "s", "c")
    assert seen["line_items"] == [{"price": "price_env", "quantity": 4}] and seen["mode"] == "subscription"


def test_no_hardcoded_prices_or_keys_in_source():
    import pathlib
    import re
    src = pathlib.Path(billing.__file__).parent
    for f in src.rglob("*.py"):
        text = f.read_text()
        assert not re.search(r"price_[A-Za-z0-9]{8,}", text), f
        assert not re.search(r"sk_(test|live)_[A-Za-z0-9]{8,}", text), f
