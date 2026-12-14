"""FastAPI app: tenant-scoped JSON API plus the dashboard."""
import json
import logging
import time
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import text

from . import __version__, billing, repo, service
from . import models as m
from .auth import AuthError, Authenticator, Principal, http_error
from .config import Settings
from .db import make_engine, make_session_factory, session_scope
from .observability import (RateLimiter, client_key, configure_logging, new_request_id, request_id_var,
                            security_headers, tenant_var)
from .tenant_config import ConfigError

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("talktrack.api")
OPEN_PATHS = ("/healthz", "/readyz", "/static", "/favicon.ico")


class RunRequest(BaseModel):
    scenario: Literal["normal", "stale", "broken"] = "normal"  # synthetic data only
    writer: Literal["template", "gemini"] | None = None
    tamper: bool = False  # demo: corrupt one number in one draft to show the verifier catching it


class FeedbackBody(BaseModel):
    rating: Literal["used", "wrong", "already_knew"]
    note: str = Field("", max_length=1000)


class ConfigBody(BaseModel):
    thresholds: dict = Field(default_factory=dict)
    playbook_overrides: dict = Field(default_factory=dict)


class KillBody(BaseModel):
    enabled: bool


class ApiKeyBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    role: Literal["admin", "member"] = "member"


class CheckoutBody(BaseModel):
    seats: int = Field(ge=1, le=10000)


def create_app(settings: Settings | None = None, *, stripe_gateway=None, jwt_key_resolver=None,
               configure_logs=False) -> FastAPI:
    settings = settings or Settings()
    settings.validate()
    if configure_logs:
        configure_logging()
    engine = make_engine(settings.database_url)
    factory = make_session_factory(engine)
    if settings.database_url.startswith("sqlite"):
        m.Base.metadata.create_all(engine)  # tests and local dev only; production uses Alembic migrations
    auth = Authenticator(settings, factory, jwt_key_resolver)
    limiter = RateLimiter(settings.rate_limit_per_min)
    run_limiter = RateLimiter(settings.run_rate_limit_per_min)
    ip_limiter = RateLimiter(settings.rate_limit_per_min * 5)  # stops credential-guessing that rotates keys

    app = FastAPI(title="talktrack", version=__version__, docs_url=None if settings.is_production else "/docs",
                  redoc_url=None, openapi_url=None if settings.is_production else "/openapi.json")
    app.state.settings, app.state.factory, app.state.engine = settings, factory, engine

    # ---------------------------------------------------------------- middleware
    @app.middleware("http")
    async def wrap(request: Request, call_next):
        rid = new_request_id(request.headers.get("x-request-id"))
        request_id_var.set(rid)
        tenant_var.set("")
        t0 = time.perf_counter()
        path = request.url.path
        response = None
        if not path.startswith(OPEN_PATHS) and path != "/":
            key = client_key(request)
            ok, retry = limiter.check(key)
            if ok:
                ok, retry = ip_limiter.check("ip:" + (request.client.host if request.client else "unknown"))
            if ok and request.method == "POST" and path == "/api/run":
                ok, retry = run_limiter.check(key)
            if not ok:
                response = JSONResponse({"detail": "Too many requests"}, status_code=429,
                                        headers={"Retry-After": str(retry)})
        if response is None:
            try:
                response = await call_next(request)
            except Exception:
                log.exception("unhandled error")
                response = JSONResponse({"detail": "Internal error", "request_id": rid}, status_code=500)
        response.headers["X-Request-ID"] = rid
        for k, v in security_headers(request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https").items():
            if k != "Cache-Control" or path.startswith("/api"):
                response.headers[k] = v
        log.info("request", extra={"fields": {"method": request.method, "path": path, "status": response.status_code,
                                              "ms": round((time.perf_counter() - t0) * 1000, 1)}})
        return response

    # ---------------------------------------------------------------- dependencies
    def principal(request: Request) -> Principal:
        try:
            p = auth.authenticate(request)
        except AuthError as e:
            raise http_error(e) from None
        tenant_var.set(p.tenant_id)
        return p

    def admin(p: Principal = Depends(principal)) -> Principal:
        if not p.is_admin:
            raise HTTPException(403, "Admin role required")
        return p

    def rid():
        return request_id_var.get()

    # ---------------------------------------------------------------- public
    @app.get("/healthz")
    def healthz():
        return {"ok": True, "version": __version__}

    @app.get("/readyz")
    def readyz():
        try:
            with factory() as s:
                s.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse({"ready": False}, status_code=503)
        return {"ready": True}

    @app.get("/api/config")
    def config():
        return {"data_source": settings.data_source, "writer": settings.writer, "model": settings.gemini_model,
                "kill_switch": settings.kill_switch, "demo_scenarios": settings.data_source == "synthetic",
                "auth_mode": auth.mode, "billing_enforced": settings.effective_billing_enforced}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    # ---------------------------------------------------------------- identity
    @app.get("/api/me")
    def me(p: Principal = Depends(principal)):
        with factory() as s:
            t = repo.get_tenant(s, p.tenant_id)
            return {"tenant": {"id": t.id, "slug": t.slug, "name": t.name, "kill_switch": t.kill_switch},
                    "role": p.role, "method": p.method, "actor": p.actor}

    # ---------------------------------------------------------------- runs
    @app.post("/api/run")
    def run(req: RunRequest, p: Principal = Depends(principal)):
        if req.scenario != "normal" and settings.data_source != "synthetic":
            raise HTTPException(422, "scenarios are only available with synthetic data")
        try:
            return service.execute_run(settings, factory, p, req.scenario, req.writer, req.tamper, rid())
        except service.RunDenied as e:
            raise HTTPException(e.status, e.message) from None

    def _summary(r):
        return {"id": r.id, "run_id": r.run_id, "status": r.status, "as_of": r.as_of, "scenario": r.scenario,
                "stats": r.stats, "writer": r.writer, "created_at": r.created_at.isoformat(), "created_by": r.created_by}

    @app.get("/api/runs")
    def runs(limit: int = 30, p: Principal = Depends(principal)):
        with factory() as s:
            return [_summary(r) for r in repo.list_runs(s, p.tenant_id, limit)]

    @app.get("/api/runs/{run_pk}")
    def run_detail(run_pk: str, p: Principal = Depends(principal)):
        with factory() as s:
            r = repo.get_run(s, p.tenant_id, run_pk)
            if r is None:
                raise HTTPException(404, "Run not found")
            return r.result

    @app.get("/api/runs/{run_pk}/report.md", response_class=PlainTextResponse)
    def run_report(run_pk: str, p: Principal = Depends(principal)):
        with factory() as s:
            r = repo.get_run(s, p.tenant_id, run_pk)
            if r is None or not r.markdown:
                raise HTTPException(404, "Run not found")
            return PlainTextResponse(r.markdown, headers={"Content-Disposition": f'attachment; filename="talk_tracks_{r.run_id}.md"'})

    @app.get("/api/latest")
    def latest(p: Principal = Depends(principal)):
        with factory() as s:
            r = repo.latest_run(s, p.tenant_id)
            if r is None:
                raise HTTPException(404, "no run yet")
            return r.result

    @app.get("/api/latest/report.md", response_class=PlainTextResponse)
    def latest_report(p: Principal = Depends(principal)):
        with factory() as s:
            r = repo.latest_run(s, p.tenant_id)
            if r is None or not r.markdown:
                raise HTTPException(404, "no run yet")
            return r.markdown

    # ---------------------------------------------------------------- items and feedback
    @app.get("/api/items/{item_id}")
    def item(item_id: str, p: Principal = Depends(principal)):
        with factory() as s:
            it = repo.get_item(s, p.tenant_id, item_id)
            if it is None:
                raise HTTPException(404, "Item not found")
            fb = [{"rating": f.rating, "note": f.note, "created_at": f.created_at.isoformat()}
                  for f in repo.list_feedback(s, p.tenant_id, item_id)]
            return {"id": it.id, "kind": it.kind, "title": it.title, "subtitle": it.subtitle, "status": it.status,
                    "problems": it.problems, "evidence": it.evidence, **it.content, "feedback": fb}

    @app.post("/api/items/{item_id}/feedback")
    def feedback(item_id: str, body: FeedbackBody, p: Principal = Depends(principal)):
        with session_scope(factory) as s:
            row = repo.upsert_feedback(s, p.tenant_id, item_id, p.user_key, body.rating, body.note)
            if row is None:
                raise HTTPException(404, "Item not found")
            return {"item_id": item_id, "rating": row.rating}

    @app.get("/api/feedback/summary")
    def feedback_summary(p: Principal = Depends(principal)):
        with factory() as s:
            return repo.feedback_summary(s, p.tenant_id)

    # ---------------------------------------------------------------- tenant config (admin writes)
    @app.get("/api/tenant-config")
    def get_cfg(p: Principal = Depends(principal)):
        with factory() as s:
            c = repo.latest_config(s, p.tenant_id)
            return {"version": c.version if c else 0, "thresholds": c.thresholds if c else {},
                    "playbook_overrides": c.playbook_overrides if c else {}}

    @app.put("/api/tenant-config")
    def put_cfg(body: ConfigBody, p: Principal = Depends(admin)):
        try:
            return service.update_config(factory, p, body.thresholds, body.playbook_overrides, rid())
        except ConfigError as e:
            raise HTTPException(422, str(e)) from None

    # ---------------------------------------------------------------- admin
    @app.get("/api/audit")
    def audit(limit: int = 100, p: Principal = Depends(admin)):
        with factory() as s:
            return [{"at": a.created_at.isoformat(), "actor": a.actor, "action": a.action, "target": a.target,
                     "request_id": a.request_id, "detail": a.detail} for a in repo.list_audit(s, p.tenant_id, limit)]

    @app.post("/api/admin/kill-switch")
    def kill(body: KillBody, p: Principal = Depends(admin)):
        with session_scope(factory) as s:
            t = repo.get_tenant(s, p.tenant_id)
            t.kill_switch = body.enabled
            repo.add_audit(s, t.id, p.actor, "tenant.kill_switch", str(body.enabled), rid())
            return {"kill_switch": t.kill_switch}

    @app.post("/api/admin/api-keys")
    def new_key(body: ApiKeyBody, p: Principal = Depends(admin)):
        with session_scope(factory) as s:
            row, plaintext = repo.create_api_key(s, p.tenant_id, body.name, body.role)
            repo.add_audit(s, p.tenant_id, p.actor, "api_key.create", row.prefix, rid(), {"role": row.role})
            return {"id": row.id, "prefix": row.prefix, "role": row.role, "key": plaintext,
                    "note": "Store this key now. It cannot be shown again."}

    @app.get("/api/admin/api-keys")
    def keys(p: Principal = Depends(admin)):
        with factory() as s:
            return [{"id": k.id, "prefix": k.prefix, "name": k.name, "role": k.role, "revoked": k.revoked,
                     "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None}
                    for k in repo.list_api_keys(s, p.tenant_id)]

    @app.delete("/api/admin/api-keys/{key_id}")
    def revoke(key_id: str, p: Principal = Depends(admin)):
        with session_scope(factory) as s:
            if not repo.revoke_api_key(s, p.tenant_id, key_id):
                raise HTTPException(404, "Key not found")
            repo.add_audit(s, p.tenant_id, p.actor, "api_key.revoke", key_id, rid())
            return {"revoked": True}

    # ---------------------------------------------------------------- billing
    def gateway():
        if stripe_gateway is not None:
            return stripe_gateway
        try:
            return billing.StripeGateway(settings)
        except billing.BillingConfigError as e:
            raise HTTPException(503, f"Billing is not configured: {e}") from None

    @app.get("/api/billing")
    def billing_status(p: Principal = Depends(admin)):
        with factory() as s:
            sub = repo.get_subscription(s, p.tenant_id)
            ok, reason = billing.check_entitlement(sub, settings.billing_grace_days)
            return {"status": sub.status, "seats": sub.seats, "entitled": ok, "reason": reason,
                    "enforced": settings.effective_billing_enforced,
                    "current_period_end": sub.current_period_end.isoformat() if sub.current_period_end else None}

    @app.post("/api/billing/checkout")
    def checkout(body: CheckoutBody, p: Principal = Depends(admin)):
        gw = gateway()
        with session_scope(factory) as s:
            t = repo.get_tenant(s, p.tenant_id)
            sub = repo.get_subscription(s, t.id)
            if not sub.stripe_customer_id:
                sub.stripe_customer_id = gw.create_customer(t.id, t.name)
            try:
                sess = gw.create_checkout_session(sub.stripe_customer_id, t.id, body.seats,
                                                  f"{settings.app_base_url}/?billing=success",
                                                  f"{settings.app_base_url}/?billing=cancelled")
            except billing.BillingConfigError as e:
                raise HTTPException(503, f"Billing is not configured: {e}") from None
            repo.add_audit(s, t.id, p.actor, "billing.checkout_started", sess["id"], rid(), {"seats": body.seats})
            return {"url": sess["url"]}

    @app.post("/api/billing/webhook")
    async def webhook(request: Request):
        payload = await request.body()
        try:
            billing.verify_signature(payload, request.headers.get("stripe-signature", ""), settings.stripe_webhook_secret)
            event = json.loads(payload)
            event["id"], event["type"]  # noqa: B018  (shape check)
        except (billing.SignatureError, ValueError, KeyError):
            raise HTTPException(400, "Invalid webhook") from None
        with session_scope(factory) as s:
            outcome = billing.handle_event(s, event)
        log.info("stripe event", extra={"fields": {"event": event["type"], "outcome": outcome}})
        return Response(json.dumps({"received": True, "outcome": outcome}), media_type="application/json")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app(configure_logs=True)
