# Talktrack

Weekly talk tracks for territory sales managers (TSMs) and monthly action items for stores, built from customer data. Every number and quote in the output is traceable to a computed record, and anything that fails verification is replaced by plain data points.

```
data source -> quality gates -> insight records -> playbooks + writer -> verifier -> delivery
 (CSV/BigQuery)  block/suppress   deterministic     template or Gemini    numbers, quotes,   markdown + dashboard
                                                                          directions, questions
```

## Quick start

```bash
pip install -e ".[dev]"
make test                 # 21 tests
python -m talktrack.cli run                    # writes output/talk_tracks.md
python -m talktrack.cli run --scenario stale   # freshness gate blocks the refresh
python -m talktrack.cli run --tamper           # a corrupted draft is caught and falls back
make serve                # dashboard at http://localhost:8080
```

With the default `DATA_SOURCE=synthetic` the app runs on built-in demo data with planted problems. Nothing else is needed.

## What each part does

| Module | Job |
|---|---|
| `gates.py` | Freshness, row count, key uniqueness, range checks. Each returns block, suppress or warn. |
| `insights.py` | Deterministic insight records (current, baseline, change, id). Thresholds live in `config.py`. |
| `playbooks.yaml` | What a TSM should ask, offer and avoid per insight type. Versioned; bump `version` on every edit. |
| `llm.py` | `TemplateWriter` (no model) and `GeminiWriter` (Vertex AI, JSON schema, temperature 0.1). Same output shape. |
| `verify.py` | Numbers match the cited records, quotes are verbatim, direction words match the sign, playbook questions are present. |
| `pipeline.py` | Runs everything, stamps run id, data snapshot id, playbook version and model on every output. |
| `api.py` | `POST /api/run`, `GET /api/latest`, `GET /api/latest/report.md`, `GET /healthz`, and the dashboard at `/`. |

## Put the demo online in about five minutes

No installs needed. Everything runs in your browser.

1. In the [Google Cloud console](https://console.cloud.google.com), create a project and attach a billing account. Light demo use stays inside the free tier, but a card is required. Add a $5 budget alert under Billing.
2. Open **Cloud Shell** (the terminal icon at the top right of the console).
3. Run:
   ```bash
   gh auth login --web           # the repo is private; follow the prompts
   gh repo clone anotherilovedataguy/talktracks && cd talktracks
   PROJECT=your-project-id ./deploy/deploy-demo.sh
   ```
4. The script prints a `https://...run.app` link. Open it on any device.

It uses built-in sample data and no AI model, so it costs almost nothing and exposes no real data. Set `PUBLIC=0` to require Google sign-in. If Google blocks public access (an organisation policy), use `PUBLIC=0`. Delete it with the command the script prints.

## Use your real data

Two tables with these columns (see `data.py`):

- weekly: `customer_id, store_id, tsm, week, sales, lookups, unavailable_pct, delivery_days, weeks_since_visit`
- notes: `customer_id, week, text`

**CSV:** set `DATA_SOURCE=csv`, `CSV_PATH`, `NOTES_PATH`. Examples are in `data/`.
**BigQuery:** set `DATA_SOURCE=bigquery`, `BQ_TABLE`, `BQ_NOTES_TABLE`. Map your own columns in a view if names differ.

Add more metrics by adding a rule in `insights.build_insights`, a claim sentence in `claim_text`, an entry in `playbooks.yaml`, and a test.

## Turn on Gemini

```bash
pip install -e ".[gemini]"
export WRITER=gemini GCP_PROJECT=my-project GCP_LOCATION=us-central1 GEMINI_MODEL=gemini-3.8-flash
gcloud auth application-default login
```

The writer only phrases records and playbook entries. The verifier still checks every claim, so a wrong number, altered quote or flipped direction triggers the fallback. If Vertex errors or times out, that item falls back and the run continues. **The Gemini adapter has not been run against a live endpoint in development**; run it once on your data and check the fallback rate before relying on it. Pin an exact model version in production.

## Deploy

**Docker:** `docker build -t talktrack . && docker run -p 8080:8080 talktrack`

**Google Cloud:** `PROJECT=my-project ./deploy/cloudrun.sh` builds the image, creates a least-privilege service account, deploys the dashboard to Cloud Run (authenticated access only), and creates a weekly Cloud Run Job plus a Cloud Scheduler trigger (Mondays 06:00 Chicago). Read the script first; it creates real resources.

**Kill switch:** `gcloud run services update talktrack --update-env-vars KILL_SWITCH=1` stops all output without a deploy.

## Rollout checklist

1. Run on a snapshot of 50 customers with `WRITER=template` and read every item.
2. Turn on Gemini in shadow mode: compare verifier pass rate and fallback rate against the template run.
3. Pilot with a holdout group of TSMs who do not receive items; collect usefulness ratings (useful, wrong, already knew).
4. Tune thresholds in `config.py` and playbooks from the ratings.

## Known gaps

- Run history is in memory and the report file is overwritten each run. Add a table or bucket if you need an audit trail.
- The dashboard has no login of its own. Rely on Cloud Run IAM or put it behind IAP.
- Insights compare to each customer's own recent weeks only. No peer baselines, seasonality or persistence tracking yet.
- Note tagging is keyword-based. A Gemini tagging step with a JSON schema is the next upgrade.
