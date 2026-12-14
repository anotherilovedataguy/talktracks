from fastapi.testclient import TestClient

from talktrack.api import create_app
from talktrack.config import Settings


def client(tmp_path, **kw):
    return TestClient(create_app(Settings(data_source="synthetic", output_dir=str(tmp_path), **kw)))


def test_health_and_index(tmp_path):
    c = client(tmp_path)
    assert c.get("/healthz").json()["ok"] is True
    assert "TALKTRACK" in c.get("/").text
    assert c.get("/static/app.js").status_code == 200


def test_run_then_report(tmp_path):
    c = client(tmp_path)
    assert c.get("/api/latest").status_code == 404
    r = c.post("/api/run", json={"scenario": "normal"}).json()
    assert r["status"] == "ok" and r["stats"]["verified"] == 6
    assert "Weekly talk tracks" in c.get("/api/latest/report.md").text
    assert (tmp_path / "talk_tracks.md").exists()


def test_bad_scenario_rejected(tmp_path):
    assert client(tmp_path).post("/api/run", json={"scenario": "nope"}).status_code == 422


def test_blocked_run_over_api(tmp_path):
    r = client(tmp_path).post("/api/run", json={"scenario": "stale"}).json()
    assert r["status"] == "blocked" and r["graph"]["nodes"] == []
