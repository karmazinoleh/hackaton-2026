# Backend image: FastAPI deterministic core + AI harness (LLM optional by design).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SMARTHOME_DB=/data/smarthome.db

WORKDIR /app

# Deps first for layer caching.
# NB: `pip install -r requirements.txt` as-is is unsolvable on a fresh env:
# mcp 1.30.0 declares pydantic>=2.11 and the current sse-starlette 3.7.1
# metadata declares starlette>=0.49.1, while the repo pins pydantic 2.10.4 /
# starlette 0.41.3 (a combination the team's venv deliberately runs — see the
# 2026-12-05 incident in TASKS.md). We reproduce that exact working set:
# all pinned packages except the two poison pins, then those two with
# --no-deps, then mcp's own transitive deps that are not pinned above
# (versions mirror the team venv).
COPY requirements.txt .
RUN grep -vE '^(mcp|sse-starlette)==' requirements.txt > reqs.base.txt \
    && pip install --no-cache-dir -r reqs.base.txt \
    && pip install --no-cache-dir --no-deps mcp==1.30.0 sse-starlette==3.7.1 \
    && pip install --no-cache-dir \
        jsonschema==4.26.0 \
        PyJWT==2.15.1 \
        python-multipart==0.0.34 \
        typing-inspection==0.4.5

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
