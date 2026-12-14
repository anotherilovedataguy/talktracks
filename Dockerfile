# Pin the base image by digest in your release pipeline; dependabot proposes updates.
FROM python:3.13-slim AS build
ENV PIP_NO_CACHE_DIR=1
WORKDIR /src
COPY pyproject.toml README.md constraints.txt ./
COPY src ./src
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -c constraints.txt ".[postgres,stripe,gemini,bigquery]"

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/opt/venv/bin:$PATH PORT=8080 OUTPUT_DIR=/tmp/output ENV=production
COPY --from=build /opt/venv /opt/venv
RUN useradd --system --uid 10001 --no-create-home app && mkdir -p /tmp/output && chown app /tmp/output
USER 10001
WORKDIR /app
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/healthz')"
# Cloud Run sets $PORT. Jobs override the command: `talktrack db upgrade` (migrations) or `talktrack scheduled-run`.
CMD ["sh", "-c", "uvicorn talktrack.api:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
