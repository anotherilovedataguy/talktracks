"""Data access. Every function that touches tenant data takes tenant_id first and filters on it.

The only intentionally global lookups are the ones used to *find* the tenant during authentication
(find_api_key, tenant_by_org, tenant_by_slug). Nothing else may query a tenant table without a tenant filter.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.orm import Session

from . import models as m

ROLES = ("admin", "member")
RATINGS = ("used", "wrong", "already_knew")


def _now():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- tenants
def create_tenant(s: Session, slug: str, name: str, external_org_id: str | None = None) -> m.Tenant:
    t = m.Tenant(slug=slug, name=name, external_org_id=external_org_id)
    s.add(t)
    s.flush()
    s.add(m.Subscription(tenant_id=t.id))
    s.flush()
    return t


def get_tenant(s: Session, tenant_id: str) -> m.Tenant | None:
    return s.get(m.Tenant, tenant_id)


def tenant_by_slug(s: Session, slug: str):
    return s.scalar(select(m.Tenant).where(m.Tenant.slug == slug))


def tenant_by_org(s: Session, org_id: str):
    return s.scalar(select(m.Tenant).where(m.Tenant.external_org_id == org_id))


def list_tenants(s: Session):
    return list(s.scalars(select(m.Tenant).order_by(m.Tenant.slug)))


# ---------------------------------------------------------------- api keys
def _hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_api_key(s: Session, tenant_id: str, name: str, role: str = "member"):
    """Returns (row, plaintext). The plaintext is shown once and never stored."""
    if role not in ROLES:
        raise ValueError("role must be admin or member")
    prefix = "tt_" + secrets.token_hex(4)
    plaintext = f"{prefix}_{secrets.token_urlsafe(32)}"
    row = m.ApiKey(tenant_id=tenant_id, prefix=prefix, key_hash=_hash_key(plaintext), name=name[:100], role=role)
    s.add(row)
    s.flush()
    return row, plaintext


def find_api_key(s: Session, plaintext: str):
    parts = plaintext.split("_", 2)
    if len(parts) != 3 or parts[0] != "tt":
        return None
    row = s.scalar(select(m.ApiKey).where(m.ApiKey.prefix == f"tt_{parts[1]}"))
    if row is None or row.revoked:
        return None
    if not hmac.compare_digest(row.key_hash, _hash_key(plaintext)):
        return None
    row.last_used_at = _now()
    return row


def list_api_keys(s: Session, tenant_id: str):
    return list(s.scalars(select(m.ApiKey).where(m.ApiKey.tenant_id == tenant_id).order_by(m.ApiKey.created_at)))


def revoke_api_key(s: Session, tenant_id: str, key_id: str) -> bool:
    row = s.scalar(select(m.ApiKey).where(m.ApiKey.tenant_id == tenant_id, m.ApiKey.id == key_id))
    if row is None:
        return False
    row.revoked = True
    return True


# ---------------------------------------------------------------- users
def upsert_user(s: Session, tenant_id: str, subject: str, email: str | None, role: str) -> m.User:
    u = s.scalar(select(m.User).where(m.User.tenant_id == tenant_id, m.User.subject == subject))
    if u is None:
        u = m.User(tenant_id=tenant_id, subject=subject, email=email, role=role)
        s.add(u)
    else:
        u.email, u.role = email or u.email, role
    s.flush()
    return u


# ---------------------------------------------------------------- tenant config (append-only versions)
def latest_config(s: Session, tenant_id: str) -> m.TenantConfig | None:
    return s.scalar(select(m.TenantConfig).where(m.TenantConfig.tenant_id == tenant_id)
                    .order_by(m.TenantConfig.version.desc()).limit(1))


def add_config(s: Session, tenant_id: str, thresholds: dict, playbook_overrides: dict, actor: str) -> m.TenantConfig:
    cur = latest_config(s, tenant_id)
    row = m.TenantConfig(tenant_id=tenant_id, version=(cur.version + 1) if cur else 1, thresholds=thresholds,
                         playbook_overrides=playbook_overrides, created_by=actor)
    s.add(row)
    s.flush()
    return row


# ---------------------------------------------------------------- runs, items, insights
def save_run(s: Session, tenant_id: str, result: dict, created_by: str, config_version: int = 0) -> m.Run:
    meta = result.get("meta", {})
    run = m.Run(
        tenant_id=tenant_id, run_id=meta.get("run_id", secrets.token_hex(4)), status=result["status"],
        scenario=meta.get("scenario", "normal"), as_of=meta.get("as_of"), snapshot_id=meta.get("snapshot_id"),
        playbook_version=meta.get("playbook_version"), config_version=config_version, writer=meta.get("writer"),
        model=meta.get("model"), stats=result.get("stats", {}), gates=result.get("gates", {}),
        result=result, markdown=result.get("markdown", ""), created_by=created_by,
    )
    s.add(run)
    s.flush()
    item_ids = {}
    for kind, items in (("tsm", result.get("tsm_items", [])), ("store", result.get("store_items", []))):
        for it in items:
            row = m.Item(
                tenant_id=tenant_id, run_pk=run.id, kind=kind, title=it["title"], subtitle=it.get("subtitle", ""),
                tsm=it.get("tsm"), store=it.get("store"), status=it["status"], problems=it.get("problems", []),
                evidence=it.get("evidence", []),
                content={k: it.get(k, []) for k in ("claims", "questions", "offers", "avoid", "data_points")},
            )
            s.add(row)
            s.flush()
            it["id"] = row.id  # let the dashboard attach feedback to the stored item
            item_ids[row.id] = it
    for rec in result.get("insights", []):
        s.add(m.Insight(tenant_id=tenant_id, run_pk=run.id, insight_id=rec["id"], kind=rec["kind"],
                        customer_id=rec.get("customer_id", ""), store_id=rec.get("store_id", ""),
                        tsm=rec.get("tsm", ""), week=rec["week"], record=rec))
    result["db_id"] = run.id
    flag_modified(run, "result")  # in-place edits to a JSON column are not detected on their own
    s.flush()
    return run


def list_runs(s: Session, tenant_id: str, limit: int = 30):
    q = select(m.Run).where(m.Run.tenant_id == tenant_id).order_by(m.Run.created_at.desc()).limit(min(limit, 200))
    return list(s.scalars(q))


def get_run(s: Session, tenant_id: str, run_pk: str):
    return s.scalar(select(m.Run).where(m.Run.tenant_id == tenant_id, m.Run.id == run_pk))


def latest_run(s: Session, tenant_id: str):
    return s.scalar(select(m.Run).where(m.Run.tenant_id == tenant_id).order_by(m.Run.created_at.desc()).limit(1))


def list_items(s: Session, tenant_id: str, run_pk: str):
    return list(s.scalars(select(m.Item).where(m.Item.tenant_id == tenant_id, m.Item.run_pk == run_pk)))


def get_item(s: Session, tenant_id: str, item_id: str):
    return s.scalar(select(m.Item).where(m.Item.tenant_id == tenant_id, m.Item.id == item_id))


# ---------------------------------------------------------------- feedback
def upsert_feedback(s: Session, tenant_id: str, item_id: str, user_key: str, rating: str, note: str):
    if rating not in RATINGS:
        raise ValueError("rating must be used, wrong or already_knew")
    if get_item(s, tenant_id, item_id) is None:
        return None
    row = s.scalar(select(m.Feedback).where(m.Feedback.tenant_id == tenant_id, m.Feedback.item_id == item_id,
                                            m.Feedback.user_key == user_key))
    if row is None:
        row = m.Feedback(tenant_id=tenant_id, item_id=item_id, user_key=user_key, rating=rating, note=note[:1000])
        s.add(row)
    else:
        row.rating, row.note = rating, note[:1000]
    s.flush()
    return row


def list_feedback(s: Session, tenant_id: str, item_id: str | None = None):
    q = select(m.Feedback).where(m.Feedback.tenant_id == tenant_id)
    if item_id:
        q = q.where(m.Feedback.item_id == item_id)
    return list(s.scalars(q.order_by(m.Feedback.created_at.desc()).limit(500)))


def feedback_summary(s: Session, tenant_id: str) -> dict:
    out = {r: 0 for r in RATINGS}
    for rating, n in s.execute(select(m.Feedback.rating, func.count()).where(m.Feedback.tenant_id == tenant_id)
                               .group_by(m.Feedback.rating)):
        out[rating] = n
    total = sum(out.values())
    return {"counts": out, "total": total, "useful_rate": round(out["used"] / total, 3) if total else None}


# ---------------------------------------------------------------- audit
def add_audit(s: Session, tenant_id: str, actor: str, action: str, target: str = "", request_id: str = "",
              detail: dict | None = None):
    s.add(m.AuditLog(tenant_id=tenant_id, actor=actor[:100], action=action, target=target[:100],
                     request_id=request_id[:64], detail=detail or {}))
    s.flush()


def list_audit(s: Session, tenant_id: str, limit: int = 100):
    q = select(m.AuditLog).where(m.AuditLog.tenant_id == tenant_id).order_by(m.AuditLog.created_at.desc())
    return list(s.scalars(q.limit(min(limit, 500))))


# ---------------------------------------------------------------- subscriptions
def get_subscription(s: Session, tenant_id: str) -> m.Subscription:
    sub = s.scalar(select(m.Subscription).where(m.Subscription.tenant_id == tenant_id))
    if sub is None:
        sub = m.Subscription(tenant_id=tenant_id)
        s.add(sub)
        s.flush()
    return sub


def subscription_by_customer(s: Session, customer_id: str):
    return s.scalar(select(m.Subscription).where(m.Subscription.stripe_customer_id == customer_id))
