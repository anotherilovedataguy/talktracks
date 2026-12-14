"""Per-tenant overrides of thresholds and playbook entries, with strict validation.

Overrides can only change values of keys that already exist. They cannot add insight types, so a tenant can
never make the pipeline say something the verifier has no rule for.
"""
import copy

from .config import THRESHOLDS
from .playbooks import load

BOUNDS = {
    "unavail_pts": (0.5, 50),
    "delivery_days": (0.1, 10),
    "sales_drop_pct": (-90, -1),
    "visit_weeks": (1, 52),
    "store_min_customers": (1, 50),
}
MAX_LIST = 6
MAX_TEXT = 300


class ConfigError(ValueError):
    pass


def validate_thresholds(raw):
    if not isinstance(raw, dict):
        raise ConfigError("thresholds must be an object")
    out = {}
    for k, v in raw.items():
        if k not in THRESHOLDS:
            raise ConfigError(f"unknown threshold: {k}")
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ConfigError(f"threshold {k} must be a number")
        lo, hi = BOUNDS[k]
        if not lo <= v <= hi:
            raise ConfigError(f"threshold {k} must be between {lo} and {hi}")
        out[k] = v
    return out


def _text(v, where):
    if not isinstance(v, str) or not v.strip() or len(v) > MAX_TEXT:
        raise ConfigError(f"{where} must be a non-empty string of at most {MAX_TEXT} characters")
    return v.strip()


def validate_overrides(raw):
    if not isinstance(raw, dict):
        raise ConfigError("playbook_overrides must be an object")
    base = load()["entries"]
    out = {}
    for kind, entry in raw.items():
        if kind not in base:
            raise ConfigError(f"unknown insight type: {kind}")
        if not isinstance(entry, dict):
            raise ConfigError(f"{kind}: entry must be an object")
        clean = {}
        for field, v in entry.items():
            if field == "ask":
                if not isinstance(v, list) or len(v) > MAX_LIST:
                    raise ConfigError(f"{kind}.ask must be a list of at most {MAX_LIST} questions")
                clean["ask"] = [_text(q, f"{kind}.ask") for q in v]
            elif field in ("offer", "avoid"):
                clean[field] = _text(v, f"{kind}.{field}")
            else:
                raise ConfigError(f"{kind}: unknown field {field}")
        out[kind] = clean
    return out


def effective_playbooks(overrides, config_version=0):
    """Defaults with tenant overrides applied. The version string records that overrides were used."""
    pb = copy.deepcopy(load())
    for kind, entry in (overrides or {}).items():
        pb["entries"][kind].update(entry)
    if overrides:
        pb["version"] = f"{pb['version']}+t{config_version}"
    return pb
