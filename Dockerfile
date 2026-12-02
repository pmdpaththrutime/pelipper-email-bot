FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first so this layer is cached until pyproject.toml / uv.lock change.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY bot ./bot
COPY routes.toml ./

# State lives on the Disco volume mounted here (see disco.json).
ENV PATH="/app/.venv/bin:$PATH" \
    BOT_DATA_DIR=/data

# Disco's cron service overrides this with the same command.
CMD ["python", "-m", "bot.main"]
