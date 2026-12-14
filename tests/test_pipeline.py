import pandas as pd
import pytest

from talktrack import data, pipeline
from talktrack import playbooks as pb
from talktrack.config import Settings
from talktrack.gates import run_gates
from talktrack.insights import build_insights
from talktrack.llm import TemplateWriter
from talktrack.verify import verify

CUR = data.WEEKS[-1]


@pytest.fixture
def settings(tmp_path):
    return Settings(data_source="synthetic", output_dir=str(tmp_path))


def test_normal_run_all_verified(settings):
    res = pipeline.run(settings)
    assert res["status"] == "ok"
    assert res["stats"] == {"verified": 6, "fallback": 0, "insights": 10}
    kinds = {i["kind"] for i in res["insights"]}
    assert kinds == {"unavail", "delivery", "sales", "visit", "note", "store_unavail"}


def test_stale_data_blocks_refresh(settings):
    res = pipeline.run(settings, "stale")
    assert res["status"] == "blocked"
    assert res["tsm_items"] == [] and "freshness" in res["gates"]["blocks"][0]


def test_broken_feature_is_suppressed_not_blocking(settings):
    res = pipeline.run(settings, "broken")
    assert res["status"] == "ok"
    assert "unavailable_pct" in res["gates"]["suppressed"]
    assert not any(i["kind"] in ("unavail", "store_unavail") for i in res["insights"])


def test_tamper_is_caught_and_falls_back(settings):
    res = pipeline.run(settings, do_tamper=True)
    assert res["stats"]["fallback"] == 1
    bad = [i for i in res["tsm_items"] if i["status"] == "fallback"][0]
    assert bad["claims"] == [] and bad["data_points"]
    assert any("not in the cited records" in p for p in bad["problems"])


def test_writer_failure_falls_back_without_blocking(settings, monkeypatch):
    class Boom:
        name, model = "boom", "x"

        def write(self, *a):
            raise RuntimeError("vertex unavailable")

    monkeypatch.setattr(pipeline, "get_writer", lambda *a, **k: Boom())
    res = pipeline.run(settings)
    assert res["status"] == "ok" and res["stats"]["verified"] == 0
    assert all("writer error" in " ".join(i["problems"]) for i in res["tsm_items"])


def test_kill_switch(tmp_path):
    res = pipeline.run(Settings(kill_switch=True, output_dir=str(tmp_path)))
    assert res["status"] == "disabled"


def test_run_is_stamped(settings):
    m = pipeline.run(settings)["meta"]
    assert m["playbook_version"] == pb.load()["version"] and len(m["snapshot_id"]) == 10 and m["run_id"]


def test_same_data_same_snapshot(settings):
    assert pipeline.run(settings)["meta"]["snapshot_id"] == pipeline.run(settings)["meta"]["snapshot_id"]


# ---- verifier unit tests: each check must catch its own corruption
def _setup():
    df, notes = data.make_synthetic()
    ins = build_insights(df, notes, CUR, 6, set())
    by_id = {i.id: i for i in ins}
    playbooks = pb.load()
    return ins, by_id, playbooks


def _draft(kind):
    ins, by_id, playbooks = _setup()
    rec = [i for i in ins if i.kind == kind][0]
    return rec, by_id, playbooks, TemplateWriter().write([rec], playbooks)


def test_verifier_passes_clean_drafts():
    for kind in ("unavail", "delivery", "sales", "visit", "note", "store_unavail"):
        _, by_id, playbooks, d = _draft(kind)
        assert verify(d, by_id, playbooks) == [], kind


def test_verifier_catches_wrong_number():
    _, by_id, playbooks, d = _draft("sales")
    d["claims"][0]["text"] = d["claims"][0]["text"].replace("$", "$9")
    assert verify(d, by_id, playbooks)


def test_verifier_catches_altered_quote():
    _, by_id, playbooks, d = _draft("note")
    d["claims"][0]["text"] = d["claims"][0]["text"].replace("out of stock", "in stock")
    assert any("quote" in p for p in verify(d, by_id, playbooks))


def test_verifier_catches_wrong_direction():
    _, by_id, playbooks, d = _draft("sales")
    d["claims"][0]["text"] = d["claims"][0]["text"].replace("were", "were up; they were")
    assert any("direction" in p for p in verify(d, by_id, playbooks))


def test_verifier_catches_unknown_id_and_missing_questions():
    _, by_id, playbooks, d = _draft("unavail")
    d["claims"][0]["ids"] = ["nope"]
    d["questions"] = []
    problems = verify(d, by_id, playbooks)
    assert any("unknown insight id" in p for p in problems) and any("questions missing" in p for p in problems)


# ---- gates and insight edge cases
def test_duplicate_keys_block():
    df, _ = data.make_synthetic()
    assert run_gates(pd.concat([df, df.iloc[[0]]]), CUR).blocked


def test_new_customer_without_history_gets_no_insight():
    df, notes = data.make_synthetic()
    new = df[df.customer_id == "C-1001"].copy()
    new["customer_id"] = "C-9999"
    new = new[new.week == CUR]
    ins = build_insights(pd.concat([df, new]), notes, CUR, 6, set())
    assert not any(i.customer_id == "C-9999" for i in ins)


def test_small_changes_do_not_fire():
    df, notes = data.make_synthetic()
    df = df[~df.customer_id.isin(["C-1002", "C-1003", "C-1005", "C-1007"])]
    ins = build_insights(df, notes, CUR, 6, set())
    assert not any(i.kind in ("unavail", "delivery", "sales") for i in ins)


def test_csv_source_matches_synthetic(tmp_path):
    df, notes = data.make_synthetic()
    df.to_csv(tmp_path / "w.csv", index=False)
    notes.to_csv(tmp_path / "n.csv", index=False)
    s = Settings(data_source="csv", csv_path=str(tmp_path / "w.csv"), notes_path=str(tmp_path / "n.csv"),
                 output_dir=str(tmp_path))
    res = pipeline.run(s)
    assert res["status"] == "ok" and res["stats"]["insights"] == 10
