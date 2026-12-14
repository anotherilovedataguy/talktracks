"""Settings, read from environment variables (see .env.example)."""
import os
from dataclasses import dataclass, field


def _env(name, default=""):
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    data_source: str = field(default_factory=lambda: _env("DATA_SOURCE", "synthetic"))  # synthetic | csv | bigquery
    csv_path: str = field(default_factory=lambda: _env("CSV_PATH", "data/weekly.csv"))
    notes_path: str = field(default_factory=lambda: _env("NOTES_PATH", "data/notes.csv"))
    bq_table: str = field(default_factory=lambda: _env("BQ_TABLE", ""))
    bq_notes_table: str = field(default_factory=lambda: _env("BQ_NOTES_TABLE", ""))
    writer: str = field(default_factory=lambda: _env("WRITER", "template"))  # template | gemini
    gemini_model: str = field(default_factory=lambda: _env("GEMINI_MODEL", "gemini-2.5-flash"))
    gcp_project: str = field(default_factory=lambda: _env("GCP_PROJECT", ""))
    gcp_location: str = field(default_factory=lambda: _env("GCP_LOCATION", "us-central1"))
    expected_week: str = field(default_factory=lambda: _env("EXPECTED_WEEK", ""))  # blank = latest week in data
    window: int = field(default_factory=lambda: int(_env("BASELINE_WINDOW", "6")))
    top_n: int = field(default_factory=lambda: int(_env("TOP_N_PER_TSM", "3")))
    output_dir: str = field(default_factory=lambda: _env("OUTPUT_DIR", "output"))
    kill_switch: bool = field(default_factory=lambda: _env("KILL_SWITCH", "0") == "1")

    # --- production settings (all from the environment; no defaults hold secrets) ---
    env: str = field(default_factory=lambda: _env("ENV", "development"))  # development | production
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "sqlite+pysqlite:///:memory:"))
    auth_mode: str = field(default_factory=lambda: _env("AUTH_MODE", ""))  # off | apikey | oidc | both
    oidc_issuer: str = field(default_factory=lambda: _env("OIDC_ISSUER", ""))
    oidc_audience: str = field(default_factory=lambda: _env("OIDC_AUDIENCE", ""))
    oidc_jwks_url: str = field(default_factory=lambda: _env("OIDC_JWKS_URL", ""))
    oidc_tenant_claim: str = field(default_factory=lambda: _env("OIDC_TENANT_CLAIM", "org_id"))
    oidc_role_claim: str = field(default_factory=lambda: _env("OIDC_ROLE_CLAIM", "role"))
    oidc_algorithms: str = field(default_factory=lambda: _env("OIDC_ALGORITHMS", "RS256"))
    rate_limit_per_min: int = field(default_factory=lambda: int(_env("RATE_LIMIT_PER_MIN", "120")))
    run_rate_limit_per_min: int = field(default_factory=lambda: int(_env("RUN_RATE_LIMIT_PER_MIN", "10")))
    # Stripe: test mode by default. Keys and price ids come only from the environment.
    stripe_secret_key: str = field(default_factory=lambda: _env("STRIPE_SECRET_KEY", ""))
    stripe_webhook_secret: str = field(default_factory=lambda: _env("STRIPE_WEBHOOK_SECRET", ""))
    stripe_price_id_seat: str = field(default_factory=lambda: _env("STRIPE_PRICE_ID_SEAT", ""))
    stripe_allow_live: bool = field(default_factory=lambda: _env("STRIPE_ALLOW_LIVE", "0") == "1")
    billing_enforced: str = field(default_factory=lambda: _env("BILLING_ENFORCED", ""))  # "1" | "0" | "" = by env
    billing_grace_days: int = field(default_factory=lambda: int(_env("BILLING_GRACE_DAYS", "7")))
    app_base_url: str = field(default_factory=lambda: _env("APP_BASE_URL", "http://localhost:8080"))
    # Per-tenant cost caps for model calls (a tenant row can override these)
    default_max_items_per_run: int = field(default_factory=lambda: int(_env("MAX_ITEMS_PER_RUN", "200")))
    default_max_tokens_per_run: int = field(default_factory=lambda: int(_env("MAX_TOKENS_PER_RUN", "400000")))
    max_output_tokens_per_item: int = field(default_factory=lambda: int(_env("MAX_OUTPUT_TOKENS_PER_ITEM", "1500")))
    delivery_enabled: bool = field(default_factory=lambda: _env("DELIVERY_ENABLED", "0") == "1")

    @property
    def is_production(self):
        return self.env == "production"

    @property
    def effective_auth_mode(self):
        if self.auth_mode:
            return self.auth_mode
        return "both" if self.is_production else "off"

    @property
    def effective_billing_enforced(self):
        if self.billing_enforced in ("0", "1"):
            return self.billing_enforced == "1"
        return self.is_production

    def validate(self):
        """Refuse to start in unsafe configurations."""
        problems = []
        if self.is_production:
            if self.effective_auth_mode == "off":
                problems.append("AUTH_MODE=off is not allowed when ENV=production")
            if self.database_url.startswith("sqlite"):
                problems.append("DATABASE_URL must be a Postgres URL when ENV=production")
            if not self.effective_billing_enforced:
                problems.append("BILLING_ENFORCED=0 is not allowed when ENV=production")
        if self.effective_auth_mode in ("oidc", "both") and self.is_production:
            for name in ("oidc_issuer", "oidc_audience", "oidc_jwks_url"):
                if not getattr(self, name):
                    problems.append(f"{name.upper()} is required for OIDC auth")
        if problems:
            raise RuntimeError("Unsafe configuration: " + "; ".join(problems))


# Valid ranges per feature, used by the quality gates.
RANGES = {"sales": (0, 1e7), "lookups": (0, 1e5), "unavailable_pct": (0, 1), "delivery_days": (0, 30)}

# Insight rule thresholds. Change them here, not in the rule code.
THRESHOLDS = {
    "unavail_pts": 5,       # percentage points above own baseline
    "delivery_days": 0.8,   # days above own baseline
    "sales_drop_pct": -15,  # percent change versus own baseline
    "visit_weeks": 6,       # weeks since last visit
    "store_min_customers": 2,
}
