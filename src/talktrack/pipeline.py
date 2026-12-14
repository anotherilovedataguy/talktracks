"""Orchestrates one run: gates -> insights -> drafts -> verification -> delivery items -> graph."""
import hashlib
import uuid
from datetime import datetime, timezone

from . import data as data_mod
from . import playbooks as pb
from .config import Settings
from .gates import run_gates
from .insights import build_insights
from .llm import Budget, BudgetExceeded, get_writer
from .tenant_config import effective_playbooks
from .verify import tamper as tamper_draft
from .verify import verify


def _fallback_points(insights):
    return [
        f"{i.metric}: {i.current}" + (f" (baseline {i.baseline}, change {i.delta})" if i.baseline else "")
        for i in insights
    ]


def _item(title, subtitle, draft, insights, problems, writer_error=None):
    ok = not problems and writer_error is None
    return {
        "title": title,
        "subtitle": subtitle,
        "status": "verified" if ok else "fallback",
        "problems": problems + ([f"writer error: {writer_error}"] if writer_error else []),
        "claims": draft["claims"] if ok else [],
        "questions": draft["questions"] if ok else [],
        "offers": draft["offers"] if ok else [],
        "avoid": draft["avoid"] if ok else [],
        "data_points": [] if ok else _fallback_points(insights),
        "evidence": [i.id for i in insights],
    }


def _graph(df, current, insights, tsm_items, store_items):
    nodes, links = {}, []
    status = {}
    for it in tsm_items + store_items:
        for e in it["evidence"]:
            status[e] = it["status"]

    def node(id, kind, label, **kw):
        nodes.setdefault(id, dict(id=id, kind=kind, label=label, **kw))

    cur = df[df.week == current]
    for _, r in cur.iterrows():
        node(r.tsm, "tsm", r.tsm)
        node(r.store_id, "store", r.store_id)
        node(r.customer_id, "customer", r.customer_id)
        links.append([r.tsm, r.customer_id])
        links.append([r.store_id, r.customer_id])
    for i in insights:
        node(i.id, "insight", i.kind, status=status.get(i.id, "unused"), metric=i.metric)
        anchor = i.customer_id or i.store_id
        links.append([anchor, i.id])
    return {"nodes": list(nodes.values()), "links": links}


def run(settings: Settings, scenario="normal", writer_name=None, do_tamper=False, thresholds=None,
        playbook_overrides=None, config_version=0, max_items=None, max_tokens=None):
    if settings.kill_switch:
        return {"status": "disabled", "message": "Kill switch is on (KILL_SWITCH=1). Nothing was generated."}

    playbooks = effective_playbooks(playbook_overrides, config_version) if playbook_overrides else pb.load()
    budget = Budget(max_items if max_items is not None else settings.default_max_items_per_run,
                    max_tokens if max_tokens is not None else settings.default_max_tokens_per_run)
    df, notes = data_mod.load(settings, scenario)
    expected = settings.expected_week or (data_mod.WEEKS[-1] if settings.data_source == "synthetic" else df.week.max())
    gates = run_gates(df, expected)
    snapshot = hashlib.sha1(df.to_csv(index=False).encode()).hexdigest()[:10]
    writer = get_writer(settings, writer_name)
    writer.budget = budget
    meta = {
        "run_id": uuid.uuid4().hex[:8],
        "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "as_of": expected,
        "scenario": scenario,
        "data_source": settings.data_source,
        "snapshot_id": snapshot,
        "playbook_version": playbooks["version"],
        "writer": writer.name,
        "model": writer.model,
    }
    gate_out = {"blocks": gates.blocks, "suppressed": sorted(gates.suppress), "warnings": gates.warns,
                "checks": [dict(name=n, status=s, detail=d) for n, s, d in gates.checks]}
    base = {"meta": meta, "gates": gate_out, "customers": int(df.customer_id.nunique()), "rows": int(len(df))}
    if gates.blocked:
        return {**base, "status": "blocked", "insights": [], "tsm_items": [], "store_items": [],
                "graph": {"nodes": [], "links": []}, "stats": {"verified": 0, "fallback": 0, "insights": 0},
                "markdown": "# Refresh blocked\n\n" + "\n".join(f"- {b}" for b in gates.blocks) + "\n"}

    insights = build_insights(df, notes, expected, settings.window, gates.suppress, thresholds)
    by_id = {i.id: i for i in insights}
    prio = playbooks["priority"]

    tsm_items, store_items, tampered, capped = [], [], False, 0
    for tsm in sorted({i.tsm for i in insights if i.tsm}):
        by_cust = {}
        for i in insights:
            if i.tsm == tsm and i.kind != "store_unavail":
                by_cust.setdefault(i.customer_id, []).append(i)
        ranked = sorted(by_cust.items(), key=lambda kv: -sum(prio[i.kind] for i in kv[1]))[: settings.top_n]
        for cid, recs in ranked:
            recs = sorted(recs, key=lambda i: -prio[i.kind])[:3]
            err = None
            try:
                budget.start_item()
                d = writer.write(recs, playbooks)
            except Exception as ex:  # model, network or cost-cap failure: fall back, never block the run
                d, err = {"claims": [], "questions": [], "offers": [], "avoid": [], "kinds": []}, str(ex)[:120]
                capped += isinstance(ex, BudgetExceeded)
            if do_tamper and not tampered and recs[0].kind == "unavail" and d["claims"]:
                tamper_draft(d)
                tampered = True
            problems = verify(d, by_id, playbooks) if not err else []
            it = _item(f"{cid}", f"{tsm} · {recs[0].store_id}", d, recs, problems, err)
            it["tsm"], it["store"], it["customer"] = tsm, recs[0].store_id, cid
            tsm_items.append(it)

    for r in [i for i in insights if i.kind == "store_unavail"]:
        err = None
        try:
            budget.start_item()
            d = writer.write([r], playbooks)
        except Exception as ex:
            d, err = {"claims": [], "questions": [], "offers": [], "avoid": [], "kinds": []}, str(ex)[:120]
            capped += isinstance(ex, BudgetExceeded)
        problems = verify(d, by_id, playbooks) if not err else []
        it = _item(r.store_id, "Store action item", d, [r], problems, err)
        it["store"] = r.store_id
        store_items.append(it)

    verified = sum(1 for x in tsm_items + store_items if x["status"] == "verified")
    fallback = len(tsm_items) + len(store_items) - verified
    result = {**base, "status": "ok", "insights": [i.to_dict() for i in insights], "tsm_items": tsm_items,
              "store_items": store_items, "graph": _graph(df, expected, insights, tsm_items, store_items),
              "stats": {"verified": verified, "fallback": fallback, "insights": len(insights)},
              "cost": {"capped_items": capped, "tokens_estimated": budget.tokens, "items_drafted": budget.items}}
    result["markdown"] = to_markdown(result, settings)
    return result


def to_markdown(res, settings):
    m = res["meta"]
    md = [f"# Weekly talk tracks and store actions, as of {m['as_of']}", "",
          f"Run `{m['run_id']}` · snapshot `{m['snapshot_id']}` · playbook {m['playbook_version']} · writer {m['writer']} ({m['model']})", ""]
    supp = res["gates"]["suppressed"]
    md += [f"{res['stats']['insights']} insight records. " + (f"Suppressed features: {', '.join(supp)}." if supp else "No features suppressed."), ""]

    def render(it):
        out = [f"### {it['title']} ({it['subtitle']})", ""]
        if it["status"] == "verified":
            out += [f"- {c['text']}" for c in it["claims"]]
            if it["questions"]:
                out += ["", "**Ask**"] + [f"- {q}" for q in it["questions"]]
            out += ["", "**Offer**"] + [f"- {o}" for o in it["offers"]]
            out += ["", "**Avoid**"] + [f"- {a}" for a in it["avoid"]]
        else:
            out += ["*Fallback: the draft failed verification, so only the verified data points are shown.*", ""]
            out += [f"- {p}" for p in it["data_points"]]
        out += ["", "<sub>Evidence: " + ", ".join(it["evidence"]) + "</sub>", ""]
        return out

    md += ["## TSM talk tracks", ""]
    for it in res["tsm_items"]:
        md += render(it)
    md += ["## Store action items (monthly)", ""]
    if not res["store_items"]:
        md += ["No store crossed a threshold.", ""]
    for it in res["store_items"]:
        md += render(it)
    return "\n".join(md)
