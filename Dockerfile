# syntax=docker/dockerfile:1

# ---- build: compile wheels and fetch ephemeris data -------------------------
FROM python:3.13-slim AS build

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /src
COPY requirements.txt requirements-pyjhora.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --no-deps -r requirements-pyjhora.txt

COPY scripts/fetch-ephemeris.sh scripts/
RUN sh scripts/fetch-ephemeris.sh /opt/ephe

# ---- runtime -----------------------------------------------------------------
FROM python:3.13-slim

RUN useradd --create-home --uid 10001 app
COPY --from=build /opt/venv /opt/venv
COPY --from=build /opt/ephe /opt/ephe

ENV PATH="/opt/venv/bin:$PATH" \
    SWISSEPH_PATH=/opt/ephe \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WORKERS=2

WORKDIR /srv
COPY spec ./spec
COPY app ./app

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# Calculations are serialised per process (PyJHora uses global state),
# so scale with worker processes, not threads.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${WORKERS}"]
