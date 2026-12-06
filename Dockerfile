# Golden Duck API (FastAPI + static page). Build from the repo root:
#   docker build -t golden-duck .
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000

WORKDIR /app
COPY backend/requirements.txt .
RUN pip install -r requirements.txt

# Only what the API needs: the app package and the page it serves.
COPY backend/app ./app
COPY backend/static ./static

RUN useradd --create-home --uid 10001 appuser
USER appuser
EXPOSE 8000

# One worker on purpose: the scheduler (daily rollout, 00:30 IST finalize) runs inside
# the API process; more workers would only duplicate it.
# --proxy-headers --forwarded-allow-ips="*": take the client IP from X-Forwarded-For
# so rate limits see real players, not the host's proxy. See docs/DEPLOY.md.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
