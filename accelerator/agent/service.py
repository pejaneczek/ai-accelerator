"""HTTP service for an Agent Template: `accelerator agent serve agent.yaml`.

    GET  /healthz   liveness: the process is up (no auth)
    GET  /readyz    readiness: config loaded and tools built (no auth)
    POST /v1/run    {"input": "...", "on_behalf_of": "customer-42"} -> the run result (bearer auth)

The calling system authenticates with the service token and passes the end
user in ``on_behalf_of``; both the service identity (audit.identity) and that
end user are written to every audit record of the run.
"""

from __future__ import annotations

import hmac
import logging
import threading
from typing import Any

import anthropic
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from accelerator.agent.loop import Agent
from accelerator.config import ConfigError

log = logging.getLogger("accelerator.service")


def check_service_config(cfg: dict[str, Any]) -> None:
    svc = cfg["service"]
    if not svc["auth_token"] and not svc["allow_unauthenticated"]:
        raise ConfigError(
            "service.auth_token is not set. Set it to a reference such as ${env:AGENT_SERVICE_TOKEN}, "
            "or set service.allow_unauthenticated: true for local development only."
        )


def bearer_ok(header: str | None, token: str | None) -> bool:
    if not token:
        return True
    if not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[7:].encode(), token.encode())


def build_app(agent: Agent) -> Starlette:
    cfg = agent.config
    check_service_config(cfg)
    svc = cfg["service"]
    token = svc["auth_token"] or None
    max_chars = svc["max_input_chars"]
    slots = threading.BoundedSemaphore(max(1, svc["max_concurrency"]))

    def error(status: int, message: str, **headers: str) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=status, headers=headers or None)

    async def healthz(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    async def readyz(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ready", "agent": agent.name, "model": agent.model})

    async def run(request: Request) -> JSONResponse:
        if not bearer_ok(request.headers.get("authorization"), token):
            return error(401, "missing or invalid bearer token", **{"WWW-Authenticate": "Bearer"})
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > max_chars * 4 + 4096:
            return error(413, f"request body too large (input limit is {max_chars} characters)")
        try:
            body = await request.json()
        except ValueError:
            return error(400, "body must be JSON: {\"input\": \"...\", \"on_behalf_of\": \"...\"}")
        if not isinstance(body, dict):
            return error(400, "body must be a JSON object")
        text, on_behalf_of = body.get("input"), body.get("on_behalf_of")
        if not isinstance(text, str) or not text.strip():
            return error(400, "'input' must be a non-empty string")
        if len(text) > max_chars:
            return error(413, f"'input' is {len(text)} characters; the limit is {max_chars}")
        if on_behalf_of is not None and (not isinstance(on_behalf_of, str) or len(on_behalf_of) > 200):
            return error(400, "'on_behalf_of' must be a string of at most 200 characters")
        if not slots.acquire(blocking=False):
            return error(429, "too many runs in progress; retry shortly", **{"Retry-After": "2"})
        try:
            result = await run_in_threadpool(agent.run, text, on_behalf_of=on_behalf_of)
        except anthropic.APIError as e:
            log.error("model API error: %s", e)
            return error(502, "the model API failed; the run was recorded in the audit log")
        except Exception:  # e.g. no API credentials configured, a bug in a tool handler's import
            log.exception("run failed")
            return error(500, "internal error; see the service logs (the run was recorded in the audit log)")
        finally:
            slots.release()
        return JSONResponse({
            "text": result.text,
            "stop_reason": result.stop_reason,
            "run_id": result.run_id,
            "turns": result.turns,
            "model": result.model,
            "tool_calls": [{"name": c.name, "is_error": c.is_error} for c in result.tool_calls],
            "usage": result.usage,
        })

    return Starlette(routes=[
        Route("/healthz", healthz, methods=["GET"]),
        Route("/readyz", readyz, methods=["GET"]),
        Route("/v1/run", run, methods=["POST"]),
    ])


def serve(agent: Agent) -> None:
    import uvicorn

    app = build_app(agent)
    svc = agent.config["service"]
    if not svc["auth_token"]:
        log.warning("serving WITHOUT authentication (service.allow_unauthenticated is true)")
    uvicorn.run(app, host=svc["host"], port=svc["port"], log_level="info")
