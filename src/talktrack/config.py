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
