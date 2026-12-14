import argparse
import json
import urllib.request
from pathlib import Path

from . import delivery, migrations, pipeline, repo, service
from .auth import Principal
from .config import Settings
from .db import make_engine, make_session_factory, session_scope


def _factory(settings):
    return make_session_factory(make_engine(settings.database_url))


def _post(url, body):
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 (host is validated before this is called)
        return r.status


def scheduled_run(settings, factory, deliverers=None):
    """Runs every active tenant once. Used by the weekly Cloud Run Job. Returns one summary dict per tenant."""
    deliverers = deliverers if deliverers is not None else [delivery.SlackWebhookDeliverer(_post)]
    out = []
    with session_scope(factory) as s:
        tenants = [(t.id, t.slug) for t in repo.list_tenants(s)]
    for tid, slug in tenants:
        p = Principal(tid, "system:scheduler", "admin", "system", "system")
        try:
            result = service.execute_run(settings, factory, p)
        except service.RunDenied as e:
            out.append({"tenant": slug, "status": "denied", "reason": e.message})
            continue
        with session_scope(factory) as s:
            tenant = repo.get_tenant(s, tid)
            sent = delivery.deliver_all(deliverers, tenant, result, settings.delivery_enabled)
        out.append({"tenant": slug, "status": result["status"], "stats": result.get("stats"), "delivery": sent})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="talktrack")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the pipeline once without a database and write the markdown report")
    r.add_argument("--scenario", default="normal", choices=["normal", "stale", "broken"])
    r.add_argument("--writer", choices=["template", "gemini"])
    r.add_argument("--tamper", action="store_true")
    r.add_argument("--out", default=None)
    s = sub.add_parser("serve", help="start the web app")
    s.add_argument("--host", default="0.0.0.0")  # noqa: S104
    s.add_argument("--port", type=int, default=8080)
    d = sub.add_parser("db", help="database migrations")
    d.add_argument("action", choices=["upgrade"])
    a1 = sub.add_parser("create-tenant", help="provision a customer")
    a1.add_argument("--slug", required=True)
    a1.add_argument("--name", required=True)
    a1.add_argument("--org-id", default=None, help="identity-provider organization id (for OIDC sign-in)")
    a2 = sub.add_parser("create-api-key", help="issue an API key; printed once")
    a2.add_argument("--tenant", required=True, help="tenant slug")
    a2.add_argument("--name", required=True)
    a2.add_argument("--role", default="member", choices=["admin", "member"])
    sub.add_parser("scheduled-run", help="run all active tenants (weekly job)")
    a = ap.parse_args(argv)
    settings = Settings()

    if a.cmd == "serve":
        import uvicorn

        uvicorn.run("talktrack.api:app", host=a.host, port=a.port)
        return
    if a.cmd == "db":
        migrations.upgrade(settings.database_url)
        print("database is up to date")
        return
    if a.cmd == "create-tenant":
        with session_scope(_factory(settings)) as s:
            t = repo.create_tenant(s, a.slug, a.name, a.org_id)
            print(f"created tenant {t.slug} ({t.id})")
        return
    if a.cmd == "create-api-key":
        with session_scope(_factory(settings)) as s:
            t = repo.tenant_by_slug(s, a.tenant)
            if t is None:
                raise SystemExit(f"no tenant with slug {a.tenant}")
            row, plaintext = repo.create_api_key(s, t.id, a.name, a.role)
            print(f"prefix: {row.prefix}\nkey (shown once): {plaintext}")
        return
    if a.cmd == "scheduled-run":
        summary = scheduled_run(settings, _factory(settings))
        print(json.dumps(summary, indent=1, default=str))
        raise SystemExit(1 if any(x["status"] not in ("ok", "disabled", "denied") for x in summary) else 0)

    res = pipeline.run(settings, a.scenario, a.writer, a.tamper)
    if res["status"] != "ok":
        print(res.get("message") or res["markdown"])
        raise SystemExit(2 if res["status"] == "blocked" else 0)
    out = Path(a.out or settings.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "talk_tracks.md").write_text(res["markdown"])
    st = res["stats"]
    print(f"run {res['meta']['run_id']}: {st['insights']} insights, {st['verified']} verified, "
          f"{st['fallback']} fell back. Wrote {out / 'talk_tracks.md'}")


if __name__ == "__main__":
    main()
