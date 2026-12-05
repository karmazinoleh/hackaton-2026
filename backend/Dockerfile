# Backend image: FastAPI deterministic core + AI harness (LLM optional by design).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SMARTHOME_DB=/data/smarthome.db

WORKDIR /app

# Deps: the repo's canonical reproducible snapshot (pip freeze of the verified
# demo venv — see requirements.lock header). Installed with --no-deps because
# the pinned set is intentionally inconsistent with modern PyPI metadata
# (mcp 1.30.0 declares pydantic>=2.11; sse-starlette 3.7.1 declares
# starlette>=0.49.1, both against the repo pins pydantic 2.10.4 /
# starlette 0.41.3) — a fresh resolver run is ResolutionImpossible, the same
# reason CI installs from this lock.
COPY requirements.lock .
RUN pip install --no-cache-dir --no-deps -r requirements.lock

# Import guard: catches the fastapi/starlette/pydantic mismatches from the
# 2026-12-05 incident at build time, before the container ever ships.
# (Order matters: code is copied first, then the guard, so the deps layer
# stays cacheable and the guard always tests the actual app code.)
COPY app/ app/
COPY demo/ demo/
COPY scripts/ scripts/
RUN python -c "import app.main"

# SQLite lives on a volume (parity with `rm backend/smarthome.db`)
RUN mkdir -p /data
VOLUME /data

EXPOSE 8000

# curl is absent in slim images -> use python's urllib for the healthcheck
HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=6 \
    CMD ["python", "-c", "import urllib.request as u; exit(0 if u.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
