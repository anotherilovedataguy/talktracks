"""FastAPI app: JSON API plus the dashboard."""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, pipeline
from .config import Settings

STATIC = Path(__file__).parent / "static"


class RunRequest(BaseModel):
    scenario: str = "normal"  # normal | stale | broken (synthetic data only)
    writer: str | None = None  # template | gemini
    tamper: bool = False  # demo: corrupt one number in one draft to show the verifier catching it


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="talktrack", version=__version__)
    state = {"latest": None}

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "version": __version__}

    @app.get("/api/config")
    def config():
        return {"data_source": settings.data_source, "writer": settings.writer, "model": settings.gemini_model,
                "kill_switch": settings.kill_switch, "demo_scenarios": settings.data_source == "synthetic"}

    @app.post("/api/run")
    def run(req: RunRequest):
        if req.scenario not in ("normal", "stale", "broken"):
            raise HTTPException(422, "scenario must be normal, stale or broken")
        if req.scenario != "normal" and settings.data_source != "synthetic":
            raise HTTPException(422, "scenarios are only available with synthetic data")
        res = pipeline.run(settings, req.scenario, req.writer, req.tamper)
        state["latest"] = res
        if res.get("markdown"):
            out = Path(settings.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / "talk_tracks.md").write_text(res["markdown"])
        return res

    @app.get("/api/latest")
    def latest():
        if state["latest"] is None:
            raise HTTPException(404, "no run yet")
        return state["latest"]

    @app.get("/api/latest/report.md", response_class=PlainTextResponse)
    def report():
        if state["latest"] is None or "markdown" not in state["latest"]:
            raise HTTPException(404, "no run yet")
        return state["latest"]["markdown"]

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
