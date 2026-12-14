"""Deterministic insight records. No model is involved here: every number the product quotes comes from this file."""
import re
from dataclasses import asdict, dataclass

from .config import THRESHOLDS

NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")

TAGS = {
    "stock": ("out of stock", "unavailable", "backorder"),
    "delivery": ("delivery", "arrived late"),
    "competitor": ("competitor", "another supplier"),
}


def numbers_in(text):
    return {n.replace(",", "").rstrip(".") for n in NUM.findall(text)}


def tag_note(text):
    low = text.lower()
    return [t for t, kws in TAGS.items() if any(k in low for k in kws)]


@dataclass
class Insight:
    id: str
    kind: str
    customer_id: str
    store_id: str
    tsm: str
    week: str
    metric: str
    current: str
    baseline: str = ""
    delta: str = ""
    quote: str = ""
    note_week: str = ""
    window: str = "6"

    def numbers(self):
        out = set()
        for f in (self.current, self.baseline, self.delta, self.week, self.note_week, self.window):
            out |= numbers_in(f)
        return out

    def to_dict(self):
        return asdict(self)


def build_insights(df, notes, current, window, suppress, thresholds=None):
    t = {**THRESHOLDS, **(thresholds or {})}
    out = []
    for cid, g in df.groupby("customer_id"):
        g = g.sort_values("week")
        cur_rows = g[g.week == current]
        if cur_rows.empty:
            continue
        cur = cur_rows.iloc[0]
        hist = g[g.week < current].tail(window)
        if hist.empty:
            continue  # new customer: no baseline, no insight
        meta = dict(customer_id=cid, store_id=cur.store_id, tsm=cur.tsm, week=current, window=str(window))

        if "unavailable_pct" not in suppress:
            c, b = round(cur.unavailable_pct * 100), round(hist.unavailable_pct.mean() * 100)
            if c - b >= t["unavail_pts"]:
                out.append(Insight(f"{cid}:unavail:{current}", "unavail", metric="Unavailable lookups",
                                   current=f"{c}%", baseline=f"{b}%", delta=f"+{c - b} pts", **meta))
        if "delivery_days" not in suppress:
            c, b = round(cur.delivery_days, 1), round(hist.delivery_days.mean(), 1)
            if c - b >= t["delivery_days"]:
                out.append(Insight(f"{cid}:delivery:{current}", "delivery", metric="Delivery time",
                                   current=f"{c:.1f}", baseline=f"{b:.1f}", delta=f"+{c - b:.1f}", **meta))
        if "sales" not in suppress:
            c, b = int(cur.sales), int(round(hist.sales.mean()))
            if b > 0:
                chg = round((c - b) / b * 100)
                if chg <= t["sales_drop_pct"]:
                    out.append(Insight(f"{cid}:sales:{current}", "sales", metric="Weekly sales",
                                       current=f"${c:,}", baseline=f"${b:,}", delta=f"{chg}%", **meta))
        if cur.weeks_since_visit >= t["visit_weeks"]:
            out.append(Insight(f"{cid}:visit:{current}", "visit", metric="Weeks since visit",
                               current=f"{int(cur.weeks_since_visit)} weeks", **meta))
        for _, n in notes[notes.customer_id == cid].iterrows():
            tags = tag_note(n.text)
            if tags:
                out.append(Insight(f"{cid}:note:{n.week}", "note", metric="Visit note", current=",".join(tags),
                                   quote=n.text, note_week=n.week, **meta))

    # Store level: stores where several customers show rising unavailable lookups.
    un = [i for i in out if i.kind == "unavail"]
    for store in sorted({i.store_id for i in un}):
        hits = [i for i in un if i.store_id == store]
        if len(hits) >= t["store_min_customers"]:
            n_cust = df[df.store_id == store].customer_id.nunique()
            avg = round(sum(float(h.current.rstrip("%")) for h in hits) / len(hits))
            out.append(Insight(f"{store}:store_unavail:{current}", "store_unavail", customer_id="", store_id=store,
                               tsm="", week=current, metric="Store unavailable lookups", current=str(len(hits)),
                               baseline=str(n_cust), delta=f"{avg}%", window=str(window)))
    return out


def claim_text(i):
    w = i.window
    if i.kind == "unavail":
        return f"Unavailable lookups were {i.current} in {i.week}, up from an average of {i.baseline} over the prior {w} weeks ({i.delta})."
    if i.kind == "delivery":
        return f"Delivery time was {i.current} days in {i.week}, versus a {i.baseline}-day average over the prior {w} weeks ({i.delta} days)."
    if i.kind == "sales":
        return f"Weekly sales were {i.current} in {i.week}, versus an average of {i.baseline} over the prior {w} weeks ({i.delta})."
    if i.kind == "visit":
        return f"The last visit was {i.current} ago, as of {i.week}."
    if i.kind == "note":
        return f'In {i.note_week} the visit note said: "{i.quote}"'
    return f"{i.current} of {i.baseline} customers at this store show rising unavailable lookups, averaging {i.delta} in {i.week}."
