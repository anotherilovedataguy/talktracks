"""Delivery of verified items to where reps actually look. Interface plus stubs: nothing here sends a real message
unless a transport is injected and DELIVERY_ENABLED=1. Fallback items are never delivered as talk tracks."""
import json
import urllib.parse
from dataclasses import dataclass, field

ALLOWED_WEBHOOK_HOSTS = ("hooks.slack.com", "outlook.office.com", "webhook.office.com")


class DeliveryError(ValueError):
    pass


def validate_webhook_url(url: str) -> str:
    """Guards against server-side request forgery: https only, known chat hosts only."""
    p = urllib.parse.urlparse(url)
    if p.scheme != "https" or (p.hostname or "") not in ALLOWED_WEBHOOK_HOSTS:
        raise DeliveryError("webhook must be an https URL on a supported host")
    return url


def summarize(result: dict, max_items=20):
    """Plain structure of what to send: verified items only, with their evidence ids."""
    rows = []
    for it in (result.get("tsm_items", []) + result.get("store_items", [])):
        if it["status"] != "verified":
            continue
        rows.append({"title": it["title"], "subtitle": it["subtitle"], "lines": [c["text"] for c in it["claims"]],
                     "ask": it["questions"], "evidence": it["evidence"]})
    return rows[:max_items]


def format_text(result: dict) -> str:
    m = result["meta"]
    out = [f"Talk tracks as of {m['as_of']} (run {m['run_id']})"]
    for r in summarize(result):
        out.append(f"\n*{r['title']}* ({r['subtitle']})")
        out += [f"- {x}" for x in r["lines"]]
        out += [f"? {q}" for q in r["ask"]]
    skipped = result["stats"]["fallback"]
    if skipped:
        out.append(f"\n{skipped} item(s) failed verification and were not sent.")
    return "\n".join(out)


class Deliverer:
    name = "base"

    def send(self, tenant, result: dict):
        raise NotImplementedError


@dataclass
class StubDeliverer(Deliverer):
    name: str = "stub"
    sent: list = field(default_factory=list)

    def send(self, tenant, result):
        self.sent.append({"tenant": tenant.slug, "text": format_text(result)})
        return {"delivered": True, "channel": "stub"}


class SlackWebhookDeliverer(Deliverer):
    name = "slack"

    def __init__(self, post):  # post(url, json_bytes) -> status code; injected so tests never touch the network
        self.post = post

    def send(self, tenant, result):
        url = (tenant.delivery or {}).get("slack_webhook")
        if not url:
            return {"delivered": False, "reason": "no webhook configured"}
        validate_webhook_url(url)
        status = self.post(url, json.dumps({"text": format_text(result)}).encode())
        return {"delivered": 200 <= status < 300, "channel": "slack", "status": status}


class EmailDeliverer(Deliverer):
    name = "email"

    def __init__(self, send_mail):  # send_mail(to_list, subject, body) injected
        self.send_mail = send_mail

    def send(self, tenant, result):
        to = (tenant.delivery or {}).get("emails") or []
        if not to:
            return {"delivered": False, "reason": "no recipients configured"}
        self.send_mail(to, f"Talk tracks as of {result['meta']['as_of']}", format_text(result))
        return {"delivered": True, "channel": "email", "recipients": len(to)}


def deliver_all(deliverers, tenant, result, enabled):
    if not enabled or result.get("status") != "ok":
        return [{"delivered": False, "reason": "delivery disabled" if not enabled else f"run {result.get('status')}"}]
    out = []
    for d in deliverers:
        try:
            out.append({"deliverer": d.name, **d.send(tenant, result)})
        except Exception as ex:  # one broken channel must not stop the others
            out.append({"deliverer": d.name, "delivered": False, "reason": str(ex)[:120]})
    return out
