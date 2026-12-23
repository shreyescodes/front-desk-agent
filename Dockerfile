# One image that runs the whole public copy (tools/serve.py). docs/deploy.md says what it needs.

FROM node:22-slim AS page
WORKDIR /trace
COPY trace/package.json trace/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY trace ./
RUN npm run build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PATH=/app/.venv/bin:$PATH
# Less memory for each thread. And onnxruntime does not write home about us, which would also keep us awake.
ENV MALLOC_ARENA_MAX=2 ORT_DISABLE_TELEMETRY=1
WORKDIR /app
# First what we depend on, which seldom changes, so that a change in our own code builds in seconds.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --no-install-project --no-cache
COPY core core
COPY clinic clinic
COPY server server
COPY tools tools
COPY evals/__init__.py evals/stand_in.py evals/
COPY --from=page /trace/out trace/out
RUN useradd --system frontdesk
USER frontdesk
EXPOSE 3000
CMD ["python", "-m", "tools.serve"]
