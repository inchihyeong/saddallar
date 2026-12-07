FROM python:3.14-slim@sha256:caaf356f40667c496d405780745b9ac25771c189a51dfcc42430d531ea09f8a2 AS builder

# Install exactly the versions in uv.lock (the set the CI tests ran with),
# not the newest versions pyproject.toml ranges allow. uv is pinned by digest.
COPY --from=ghcr.io/astral-sh/uv:0.12.19@sha256:04d046b13e60d6bcec73cbc5e1cad25d680dea90c8573340950a0ac2d1aef424 /uv /usr/local/bin/uv

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_PREFERENCE=only-system \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

# Build context는 AI/
COPY mcp-server/pyproject.toml mcp-server/uv.lock ./

# The application code is copied into the runtime stage (PYTHONPATH=/app);
# the venv holds only the locked third-party dependencies.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

FROM python:3.14-slim@sha256:caaf356f40667c496d405780745b9ac25771c189a51dfcc42430d531ea09f8a2 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}" \
    PYTHONPATH=/app \
    HOME=/tmp \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv

COPY mcp-server/app ./app
COPY contracts ./contracts

USER 10001:10001

EXPOSE 8000

CMD ["python", "-m", "app"]