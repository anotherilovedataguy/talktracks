"""Billing: Stripe in test mode by default, per-TSM-seat subscription, signed webhooks, entitlement gate.

Nothing here has a price, key or webhook secret hard-coded. The webhook signature check follows Stripe's
documented scheme (HMAC-SHA256 over "<timestamp>.<payload>") and needs no network or SDK.
"""
import hashlib
import hmac
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError

from . import models as m
from . import repo
from .config import Settings

ACTIVE = {"active", "trialing"}


class BillingConfigError(RuntimeError):
    pass


class SignatureError(ValueError):
    pass


class EntitlementError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------- entitlement
def _aware(dt):
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def check_entitlement(sub: m.Subscription, grace_days: int, now=None):
    """Returns (allowed, reason). Past-due subscriptions keep access for `grace_days` after the first failure."""
    now = now or datetime.now(timezone.utc)
    if sub.status in ACTIVE:
        return True, "active"
    if sub.status == "past_due":
        since = _aware(sub.past_due_since)
        if since is not None and now - since <= timedelta(days=grace_days):
            return True, "past_due_grace"
        return False, "payment past due, grace period over"
    if sub.status == "none":
        return False, "no subscription"
    return False, f"subscription {sub.status}"


# ---------------------------------------------------------------- stripe gateway (real implementation)
class StripeGateway:
    """Thin wrapper over the Stripe SDK. Refuses live keys unless STRIPE_ALLOW_LIVE=1."""

    def __init__(self, settings: Settings):
        key = settings.stripe_secret_key
        if not key:
            raise BillingConfigError("STRIPE_SECRET_KEY is not set")
        if key.startswith("sk_live") and not settings.stripe_allow_live:
            raise BillingConfigError("Live Stripe keys are blocked. Set STRIPE_ALLOW_LIVE=1 only when you go live.")
        if not key.startswith(("sk_test", "sk_live", "rk_test", "rk_live")):
            raise BillingConfigError("STRIPE_SECRET_KEY does not look like a Stripe secret key")
        self.settings = settings

    def _stripe(self):
        import stripe  # lazy: pip install '.[stripe]'

        stripe.api_key = self.settings.stripe_secret_key
        return stripe

    def create_customer(self, tenant_id, name):
        return self._stripe().Customer.create(name=name, metadata={"tenant_id": tenant_id}).id

    def create_checkout_session(self, customer_id, tenant_id, seats, success_url, cancel_url):
        price = self.settings.stripe_price_id_seat
        if not price:
            raise BillingConfigError("STRIPE_PRICE_ID_SEAT is not set")
        sess = self._stripe().checkout.Session.create(
            mode="subscription", customer=customer_id, client_reference_id=tenant_id,
            line_items=[{"price": price, "quantity": seats}],
            subscription_data={"metadata": {"tenant_id": tenant_id}},
            success_url=success_url, cancel_url=cancel_url,
        )
        return {"id": sess.id, "url": sess.url}


# ---------------------------------------------------------------- webhook
def verify_signature(payload: bytes, header: str, secret: str, now=None, tolerance=300):
    if not secret:
        raise SignatureError("webhook secret is not configured")
    try:
        parts = [p.split("=", 1) for p in header.split(",")]
        t = next(v for k, v in parts if k == "t")
        sigs = [v for k, v in parts if k == "v1"]
        ts = int(t)
    except (ValueError, StopIteration):
        raise SignatureError("malformed signature header") from None
    expected = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, s) for s in sigs):
        raise SignatureError("signature mismatch")
    if abs((now if now is not None else time.time()) - ts) > tolerance:
        raise SignatureError("timestamp outside tolerance")


def _ts(v):
    return datetime.fromtimestamp(v, tz=timezone.utc) if v else None


def _resolve_sub(s, obj):
    sub = repo.subscription_by_customer(s, obj.get("customer") or "")
    if sub is None:
        tenant_id = (obj.get("metadata") or {}).get("tenant_id") or obj.get("client_reference_id")
        if tenant_id and repo.get_tenant(s, tenant_id):
            sub = repo.get_subscription(s, tenant_id)
            if obj.get("customer"):
                sub.stripe_customer_id = obj["customer"]
    return sub


def handle_event(s, event: dict) -> str:
    """Applies a verified event. Returns 'applied', 'duplicate', 'ignored' or 'unmatched'. Idempotent by event id."""
    eid, etype = event["id"], event["type"]
    s.add(m.StripeEvent(event_id=eid, type=etype))
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        return "duplicate"
    obj = (event.get("data") or {}).get("object") or {}
    created = int(event.get("created") or 0)
    if etype == "checkout.session.completed":
        sub = _resolve_sub(s, obj)
        if sub is None:
            return "unmatched"
        if obj.get("subscription"):
            sub.stripe_subscription_id = obj["subscription"]
        return "applied"
    if etype in ("customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted"):
        sub = _resolve_sub(s, obj)
        if sub is None:
            return "unmatched"
        if created and created < (sub.last_event_created or 0):
            return "ignored"  # an older event arriving late must not undo a newer one
        status = "canceled" if etype.endswith("deleted") else obj.get("status", sub.status)
        items = ((obj.get("items") or {}).get("data")) or [{}]
        sub.stripe_subscription_id = obj.get("id", sub.stripe_subscription_id)
        sub.seats = int(items[0].get("quantity") or sub.seats or 0)
        sub.current_period_end = _ts(obj.get("current_period_end") or items[0].get("current_period_end")) or sub.current_period_end
        if status == "past_due" and sub.past_due_since is None:
            sub.past_due_since = datetime.now(timezone.utc)
        elif status != "past_due":
            sub.past_due_since = None
        sub.status = status
        sub.last_event_created = max(created, sub.last_event_created or 0)
        return "applied"
    if etype == "invoice.payment_failed":
        sub = _resolve_sub(s, obj)
        if sub is None:
            return "unmatched"
        if sub.past_due_since is None:
            sub.past_due_since = datetime.now(timezone.utc)
        if sub.status in ACTIVE:
            sub.status = "past_due"
        return "applied"
    return "ignored"
