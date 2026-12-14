"""Quality gates. Each gate returns an action: block the refresh, suppress a feature, or warn."""
from dataclasses import dataclass, field

from .config import RANGES


@dataclass
class GateResult:
    blocks: list = field(default_factory=list)
    suppress: set = field(default_factory=set)
    warns: list = field(default_factory=list)
    checks: list = field(default_factory=list)  # (name, status, detail) for the dashboard

    @property
    def blocked(self):
        return bool(self.blocks)


def run_gates(df, expected_week):
    g = GateResult()
    latest_week = df.week.max()

    if latest_week != expected_week:
        g.blocks.append(f"freshness: latest week is {latest_week}, expected {expected_week}")
        g.checks.append(("freshness", "block", f"latest {latest_week}, expected {expected_week}"))
    else:
        g.checks.append(("freshness", "pass", f"latest week {latest_week}"))

    counts = df.groupby("week").size()
    if len(counts) > 1 and counts.iloc[-1] < 0.9 * counts.iloc[:-1].mean():
        g.blocks.append("row count: latest week is far below the recent average")
        g.checks.append(("row count", "block", f"{counts.iloc[-1]} rows vs avg {counts.iloc[:-1].mean():.0f}"))
    else:
        g.checks.append(("row count", "pass", f"{counts.iloc[-1]} rows in latest week"))

    if df.duplicated(["customer_id", "week"]).any():
        g.blocks.append("key uniqueness: duplicate customer-weeks")
        g.checks.append(("key uniqueness", "block", "duplicate customer-weeks"))
    else:
        g.checks.append(("key uniqueness", "pass", "no duplicate customer-weeks"))

    latest = df[df.week == latest_week]
    for col, (lo, hi) in RANGES.items():
        bad = ((latest[col] < lo) | (latest[col] > hi) | latest[col].isna()).mean()
        if bad > 0.05:
            g.suppress.add(col)
            msg = f"{col}: {bad:.0%} of latest rows out of range, insights using it are suppressed"
            g.warns.append(msg)
            g.checks.append((f"range: {col}", "suppress", f"{bad:.0%} out of range"))
        elif bad > 0:
            g.warns.append(f"{col}: {bad:.0%} of latest rows out of range")
            g.checks.append((f"range: {col}", "warn", f"{bad:.0%} out of range"))
        else:
            g.checks.append((f"range: {col}", "pass", "all rows in range"))
    return g
