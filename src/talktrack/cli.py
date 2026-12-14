import argparse
from pathlib import Path

from . import pipeline
from .config import Settings


def main():
    ap = argparse.ArgumentParser(prog="talktrack")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the pipeline once and write the markdown report")
    r.add_argument("--scenario", default="normal", choices=["normal", "stale", "broken"])
    r.add_argument("--writer", choices=["template", "gemini"])
    r.add_argument("--tamper", action="store_true")
    r.add_argument("--out", default=None)
    s = sub.add_parser("serve", help="start the web app")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()

    if a.cmd == "serve":
        import uvicorn

        uvicorn.run("talktrack.api:app", host=a.host, port=a.port)
        return
    settings = Settings()
    res = pipeline.run(settings, a.scenario, a.writer, a.tamper)
    if res["status"] != "ok":
        print(res.get("message") or res["markdown"])
        raise SystemExit(2 if res["status"] == "blocked" else 0)
    out = Path(a.out or settings.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "talk_tracks.md").write_text(res["markdown"])
    st = res["stats"]
    print(f"run {res['meta']['run_id']}: {st['insights']} insights, {st['verified']} verified, "
          f"{st['fallback']} fell back. Wrote {out / 'talk_tracks.md'}")


if __name__ == "__main__":
    main()
