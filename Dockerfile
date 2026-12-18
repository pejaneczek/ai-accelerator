# AI Accelerator runtime image. One image serves any asset:
#   agent:      docker run ... IMAGE agent serve /assets/agent.yaml        (port 8080)
#   MCP server: docker run ... IMAGE mcp serve /assets/server.yaml         (port 8000)
# Assets (YAML, prompts, handlers, data) are mounted at /assets or baked into a
# derived image (see deploy/Dockerfile.asset). Secrets come from the environment.

FROM python:3.12-slim AS build
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY accelerator ./accelerator
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.12-slim
RUN useradd --create-home --uid 10001 app
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels

# Container defaults; every one can be overridden per environment (deploy/env/*.env).
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ACCEL_AGENT__SERVICE__HOST=0.0.0.0 \
    ACCEL_MCP__TRANSPORT=streamable-http \
    ACCEL_MCP__HTTP__HOST=0.0.0.0 \
    ACCEL_AGENT__AUDIT__SINK=stdout \
    ACCEL_MCP__AUDIT__SINK=stdout \
    ACCEL_EVAL__AUDIT__SINK=stdout \
    HEALTH_PORT=8080

USER 10001
WORKDIR /assets
EXPOSE 8080 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ['HEALTH_PORT'], timeout=3)"

ENTRYPOINT ["accelerator"]
CMD ["agent", "serve", "/assets/agent.yaml"]
