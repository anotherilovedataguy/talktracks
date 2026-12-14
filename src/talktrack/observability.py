"""Request ids, structured JSON logs, rate limiting and security headers."""
import contextvars
import hashlib
import json
import logging
import re
import sys
import time
import uuid
from collections import deque

request_id_var = contextvars.ContextVar("request_id", default="")
tenant_var = contextvars.ContextVar("tenant_id", default="")
_RID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        out = {"severity": record.levelname, "message": record.getMessage(), "logger": record.name,
               "request_id": request_id_var.get(), "tenant_id": tenant_var.get()}
        extra = getattr(record, "fields", None)
        if extra:
            out.update(extra)
        if record.exc_info:
            out["exception"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def configure_logging(level="INFO"):
    root = logging.getLogger()
    if any(getattr(h, "_talktrack", False) for h in root.handlers):
        return
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    h._talktrack = True
    root.handlers = [h]
    root.setLevel(level)


def new_request_id(incoming):
    return incoming if incoming and _RID.match(incoming) else uuid.uuid4().hex


class RateLimiter:
    """Sliding-window limiter, per process. On Cloud Run each instance counts separately, so treat the limit as
    per-instance; use Cloud Armor or a shared store for a global limit."""

    def __init__(self, limit, window=60.0, max_keys=10000, clock=time.monotonic):
        self.limit, self.window, self.max_keys, self.clock = limit, window, max_keys, clock
        self.hits = {}

    def check(self, key):
        """Returns (allowed, retry_after_seconds)."""
        now = self.clock()
        q = self.hits.setdefault(key, deque())
        while q and q[0] <= now - self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False, max(1, int(q[0] + self.window - now) + 1)
        q.append(now)
        if len(self.hits) > self.max_keys:  # drop idle keys
            for k in [k for k, v in self.hits.items() if not v or v[-1] <= now - self.window]:
                self.hits.pop(k, None)
        return True, 0


def client_key(request):
    cred = request.headers.get("x-api-key") or request.headers.get("authorization")
    if cred:
        return "c:" + hashlib.sha256(cred.encode()).hexdigest()[:16]
    return "ip:" + (request.client.host if request.client else "unknown")


CSP = ("default-src 'self'; style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
       "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def security_headers(is_https):
    h = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Content-Security-Policy": CSP,
         "X-Frame-Options": "DENY", "Cache-Control": "no-store"}
    if is_https:
        h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return h
