# syntax=docker/dockerfile:1

FROM python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS builder
WORKDIR /app

# Install build dependencies for Rust extensions (pydantic-core, cryptography, etc.)
RUN apt-get update && apt-get install -y --no-install-recommends build-essential && rm -rf /var/lib/apt/lists/*

# Install uv (pinned by SHA256 for reproducibility)
COPY --from=ghcr.io/astral-sh/uv:0.11.32@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c /uv /uvx /bin/

# Dependencies layer (cached independently of app source).
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-dev --no-emit-project -o requirements.txt && \
    uv pip install --target=/install -r requirements.txt

# App layer.
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --no-deps --target=/install .


FROM python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
LABEL org.opencontainers.image.title="s3-mcp" \
      org.opencontainers.image.description="Generic S3-protocol MCP server (stdio) for any S3-compatible endpoint." \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.source="https://github.com/JakePeralta7/s3-mcp"
RUN groupadd --system app && useradd --system --gid app --home-dir /nonexistent app
COPY --from=builder /install/ /usr/local/lib/python3.15/site-packages/
ENV PYTHONUNBUFFERED=1
USER app
ENTRYPOINT ["python", "-m", "s3_mcp"]