"""Data sources. Every source returns (weekly_df, notes_df) with the same columns.

weekly_df: customer_id, store_id, tsm, week, sales, lookups, unavailable_pct, delivery_days, weeks_since_visit
notes_df:  customer_id, week, text
"""
import random

import pandas as pd

from .config import Settings

WEEKLY_COLS = ["customer_id", "store_id", "tsm", "week", "sales", "lookups", "unavailable_pct",
               "delivery_days", "weeks_since_visit"]
NOTES_COLS = ["customer_id", "week", "text"]
WEEKS = [f"2026-W{w}" for w in range(38, 46)]

SYNTH_NOTES = [
    ("C-1003", "2026-W43", "Customer said brake pads for the fleet vans were out of stock twice and is weighing another supplier."),
    ("C-1005", "2026-W44", "Complained that the delivery arrived after noon again."),
    ("C-1007", "2026-W44", "Owner mentioned a competitor nearby is offering lower prices on filters."),
]


def make_synthetic(scenario="normal"):
    """Synthetic data with planted problems. scenario: normal | stale | broken."""
    rnd = random.Random(7)
    rows = []
    for i in range(12):
        cid, store, tsm = f"C-{1001 + i}", f"S-{i // 3 + 1:02d}", f"T-{'ABC'[i % 3]}"
        b_sales, b_unav, b_del = rnd.uniform(4000, 12000), rnd.uniform(0.05, 0.10), rnd.uniform(1.6, 2.8)
        for k, w in enumerate(WEEKS):
            ago = len(WEEKS) - 1 - k
            sales = b_sales * rnd.uniform(0.93, 1.07)
            unav = b_unav + rnd.uniform(-0.01, 0.01)
            dlv = b_del + rnd.uniform(-0.2, 0.2)
            visit = (k + i) % 4
            if cid in ("C-1002", "C-1003") and ago <= 2:
                unav += 0.07 + 0.01 * (2 - ago)
            if cid in ("C-1002", "C-1005") and ago <= 1:
                dlv += 1.6
            if cid == "C-1007" and ago <= 1:
                sales *= 0.68
            if cid == "C-1009":
                visit = max(k - 1, 0)
            rows.append(dict(customer_id=cid, store_id=store, tsm=tsm, week=w, sales=round(sales),
                             lookups=rnd.randint(40, 120), unavailable_pct=unav, delivery_days=dlv,
                             weeks_since_visit=visit))
    df = pd.DataFrame(rows, columns=WEEKLY_COLS)
    if scenario == "stale":
        df = df[df.week != WEEKS[-1]]
    if scenario == "broken":
        idx = df[df.week == WEEKS[-1]].sample(frac=0.4, random_state=1).index
        df.loc[idx, "unavailable_pct"] = 1.7
    notes = pd.DataFrame(SYNTH_NOTES, columns=NOTES_COLS)
    return df.reset_index(drop=True), notes


def load_csv(settings: Settings):
    weekly = pd.read_csv(settings.csv_path)
    try:
        notes = pd.read_csv(settings.notes_path)
    except FileNotFoundError:
        notes = pd.DataFrame(columns=NOTES_COLS)
    return weekly[WEEKLY_COLS], notes[NOTES_COLS]


def load_bigquery(settings: Settings):
    """Reads two tables with the columns documented above. Needs: pip install '.[bigquery]'."""
    from google.cloud import bigquery  # lazy import

    client = bigquery.Client(project=settings.gcp_project or None)
    weekly = client.query(f"SELECT {', '.join(WEEKLY_COLS)} FROM `{settings.bq_table}`").to_dataframe()
    notes = client.query(f"SELECT {', '.join(NOTES_COLS)} FROM `{settings.bq_notes_table}`").to_dataframe()
    return weekly, notes


def load(settings: Settings, scenario="normal"):
    if settings.data_source == "synthetic":
        return make_synthetic(scenario)
    if settings.data_source == "csv":
        return load_csv(settings)
    if settings.data_source == "bigquery":
        return load_bigquery(settings)
    raise ValueError(f"unknown DATA_SOURCE: {settings.data_source}")
