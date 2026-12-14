FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
# gemini + bigquery extras are installed so switching WRITER / DATA_SOURCE needs only env vars
RUN pip install ".[gemini,bigquery]" && useradd -m app && mkdir -p /app/output && chown app /app/output
USER app
ENV PORT=8080 OUTPUT_DIR=/app/output
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/healthz')"
# Cloud Run sets $PORT. For the scheduled batch job, override the command with: talktrack run
CMD ["sh", "-c", "uvicorn talktrack.api:app --host 0.0.0.0 --port ${PORT}"]
