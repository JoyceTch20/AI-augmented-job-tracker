# syntax=docker/dockerfile:1
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY alembic.ini ./
COPY migrations ./migrations
RUN uv sync --frozen --no-dev

# Tectonic (LaTeX), the official static build, pinned by checksum (ADR-0014).
FROM python:3.12-slim AS tectonic
ARG TARGETARCH
RUN python - <<'PY'
import hashlib, os, tarfile, urllib.request
arch = {"amd64": "x86_64", "arm64": "aarch64"}[os.environ.get("TARGETARCH", "amd64")]
sha = {
    "x86_64": "8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7",
    "aarch64": "b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8",
}[arch]
url = (
    "https://github.com/tectonic-typesetting/tectonic/releases/download/"
    f"tectonic%400.17.0/tectonic-0.17.0-{arch}-unknown-linux-musl.tar.gz"
)
data = urllib.request.urlopen(url, timeout=120).read()
assert hashlib.sha256(data).hexdigest() == sha, "tectonic checksum mismatch"
open("/tmp/t.tar.gz", "wb").write(data)
with tarfile.open("/tmp/t.tar.gz") as t:
    t.extract("tectonic", "/usr/local/bin", filter="data")
PY

FROM python:3.12-slim
COPY --from=tectonic /usr/local/bin/tectonic /usr/local/bin/tectonic
RUN useradd --system --uid 10001 --home /app careerpilot \
    && install -d -o careerpilot -g careerpilot -m 0700 /data/storage
WORKDIR /app
COPY --from=build --chown=careerpilot /app /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER careerpilot
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/live').status==200 else 1)"
CMD ["uvicorn", "careerpilot.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
