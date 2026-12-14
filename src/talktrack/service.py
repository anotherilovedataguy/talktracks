"""Use cases that combine the pipeline with the database, entitlement, caps and audit."""
from pathlib import Path

from . import billing, pipeline, repo
from .auth import Principal
from .config import Settings
from .db import session_scope
from .tenant_config import validate_overrides, validate_thresholds


class RunDenied(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def execute_run(settings: Settings, factory, principal: Principal, scenario="normal", writer=None, tamper=False,
                request_id=""):
    with session_scope(factory) as s:
        tenant = repo.get_tenant(s, principal.tenant_id)
        if tenant is None:
            raise RunDenied(404, "Unknown tenant")
        if settings.kill_switch or tenant.kill_switch:
            repo.add_audit(s, tenant.id, principal.actor, "run.blocked_kill_switch", request_id=request_id)
            return {"status": "disabled", "message": "Kill switch is on for this deployment or tenant. Nothing was generated."}
        if settings.effective_billing_enforced:
            ok, reason = billing.check_entitlement(repo.get_subscription(s, tenant.id), settings.billing_grace_days)
            if not ok:
                repo.add_audit(s, tenant.id, principal.actor, "run.denied_billing", request_id=request_id,
                               detail={"reason": reason})
                s.commit()  # keep the audit row: raising below would otherwise roll it back
                raise RunDenied(402, f"Subscription required: {reason}")
        cfg = repo.latest_config(s, tenant.id)
        result = pipeline.run(
            settings, scenario, writer, tamper,
            thresholds=cfg.thresholds if cfg else None, playbook_overrides=cfg.playbook_overrides if cfg else None,
            config_version=cfg.version if cfg else 0, max_items=tenant.max_items_per_run,
            max_tokens=tenant.max_tokens_per_run,
        )
        if result["status"] in ("ok", "blocked"):
            run = repo.save_run(s, tenant.id, result, principal.actor, cfg.version if cfg else 0)
            repo.add_audit(s, tenant.id, principal.actor, "run.create", run.id, request_id,
                           {"status": result["status"], "stats": result.get("stats", {}), "writer": result["meta"]["writer"]})
        if result["status"] == "ok" and principal.method == "dev" and settings.output_dir:
            out = Path(settings.output_dir)  # legacy single-tenant dev behavior only
            out.mkdir(parents=True, exist_ok=True)
            (out / "talk_tracks.md").write_text(result["markdown"])
        return result


def update_config(factory, principal: Principal, thresholds, overrides, request_id=""):
    thresholds, overrides = validate_thresholds(thresholds), validate_overrides(overrides)
    with session_scope(factory) as s:
        row = repo.add_config(s, principal.tenant_id, thresholds, overrides, principal.actor)
        repo.add_audit(s, principal.tenant_id, principal.actor, "config.update", f"v{row.version}", request_id,
                       {"thresholds": thresholds, "playbook_overrides": sorted(overrides)})
        return {"version": row.version, "thresholds": row.thresholds, "playbook_overrides": row.playbook_overrides}
