"""Remote MCP over streamable HTTP, with bearer-token auth and a health check.

    accelerator mcp serve server.yaml        # with transport: streamable-http

    GET  /healthz   liveness (no auth)
    *    /mcp       the MCP endpoint (Authorization: Bearer <http.auth_token>)
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from accelerator.agent.service import bearer_ok
from accelerator.config import ConfigError
from accelerator.mcp.server import build_server

log = logging.getLogger("accelerator.mcp")

PUBLIC_PATHS = {"/healthz"}


def check_http_config(cfg: Mapping[str, Any]) -> None:
    h = cfg["http"]
    if not h["auth_token"] and not h["allow_unauthenticated"]:
        raise ConfigError(
            "http.auth_token is not set. Set it to a reference such as ${env:MCP_AUTH_TOKEN}, "
            "or set http.allow_unauthenticated: true for local development only."
        )


class BearerAuth:
    """ASGI middleware: every HTTP request except PUBLIC_PATHS needs the bearer token."""

    def __init__(self, app: Any, token: str | None):
        self.app, self.token = app, token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] not in PUBLIC_PATHS:
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            if not bearer_ok(headers.get("authorization"), self.token):
                response = JSONResponse({"error": "missing or invalid bearer token"}, status_code=401,
                                        headers={"WWW-Authenticate": "Bearer"})
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def build_http_app(cfg: Mapping[str, Any]) -> Starlette:
    check_http_config(cfg)
    h = cfg["http"]
    security = None
    if h["allowed_hosts"]:
        security = TransportSecuritySettings(allowed_hosts=list(h["allowed_hosts"]), allowed_origins=[])
    app = build_server(cfg).streamable_http_app(host=h["host"], stateless_http=h["stateless"], transport_security=security)

    async def healthz(request):
        return JSONResponse({"status": "ok", "server": cfg["name"]})

    app.router.routes.insert(0, Route("/healthz", healthz, methods=["GET"]))
    app.add_middleware(BearerAuth, token=h["auth_token"] or None)
    return app


def serve_http(cfg: Mapping[str, Any]) -> None:
    import uvicorn

    app = build_http_app(cfg)
    if not cfg["http"]["auth_token"]:
        log.warning("serving MCP over HTTP WITHOUT authentication (http.allow_unauthenticated is true)")
    uvicorn.run(app, host=cfg["http"]["host"], port=cfg["http"]["port"], log_level="info")
