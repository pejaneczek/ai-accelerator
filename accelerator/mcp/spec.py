"""MCP Server Package configuration: the installing team owns `scope` and `credentials`."""

from accelerator.audit import audit_settings
from accelerator.config import ConfigSpec, Setting

MCP_SPEC = ConfigSpec(
    asset="mcp-server",
    env_prefix="ACCEL_MCP",
    env_example="SCOPE__ROOTS='{\"docs\": \"/srv/docs\"}'",
    settings=[
        Setting("name", "accelerator-docs", "Server name shown to MCP clients and recorded in audit logs.", (str,)),
        Setting("instructions", "Read-only access to the documents this team has made available.",
                "Instructions sent to the client describing what the server is for.", (str,)),
        Setting("transport", "stdio", "How the server talks to clients.", (str,), choices=("stdio", "streamable-http")),
        Setting(
            "scope.roots", None,
            "Mapping of root name -> directory the server may access, e.g. {docs: ./data}. Tool paths are "
            "written '<root>/<relative path>'. Relative directories resolve against the config file.",
            (dict,), required=True,
        ),
        Setting("scope.allow_write", False, "Expose write_document. Off by default; turning it on is the installing team's decision.", (bool,)),
        Setting("scope.max_file_bytes", 200_000, "Largest file read_document returns or write_document accepts.", (int,)),
        Setting("scope.allowed_extensions", [".md", ".txt", ".json", ".yaml", ".yml", ".csv"],
                "File extensions the server will read or write. Everything else is invisible.", (list,)),
        Setting("scope.max_results", 50, "Cap on items returned by list_documents and search_documents.", (int,)),
        Setting("tools.enabled", None, "Subset of tool names to expose (built-in and plugin); null exposes every tool the scope allows.", (list,)),
        Setting(
            "tools.plugins", [],
            "Extra tool modules: 'file.py:register' or 'package.module:register'. register(ctx) adds tools with "
            "@ctx.tool and reads ctx.credentials / ctx.scope / ctx.audit.",
            (list,),
        ),
        Setting(
            "credentials", {},
            "Secrets plugin tools need, by reference only: ${env:NAME}, ${env:NAME:-dev-default} or ${file:/run/secrets/x}. "
            "Literal values are rejected; resolved values are redacted from audit logs.",
            (dict,),
        ),
        Setting("card.environment", [], "Environment assumptions: where the server runs, what must be mounted or reachable.", (list,)),
        Setting("card.failure_modes", [], "Failure modes of plugin tools and how each is reported (built-in ones are listed automatically).", (list,)),
        # -- remote serving (transport: streamable-http) ---------------------------
        Setting("http.host", "127.0.0.1", "Interface for streamable-http. The container image sets 0.0.0.0.", (str,)),
        Setting("http.port", 8000, "Port for streamable-http. The MCP endpoint is /mcp; /healthz is unauthenticated.", (int,)),
        Setting(
            "http.auth_token", None,
            "Bearer token MCP clients must send, by reference only (e.g. ${env:MCP_AUTH_TOKEN}). "
            "The server refuses to start over HTTP without one unless http.allow_unauthenticated is true.",
            (str,),
        ),
        Setting("http.allow_unauthenticated", False, "Serve HTTP without a token. Only for local development.", (bool,)),
        Setting("http.allowed_hosts", None,
                "Host header values to accept, e.g. ['docs-mcp.internal:8000', 'docs-mcp:*'] (DNS-rebinding protection). "
                "Null accepts any Host; put the server behind your ingress.", (list,)),
        Setting("http.stateless", True, "Stateless HTTP sessions, so any replica can answer any request (no sticky sessions).", (bool,)),
        *audit_settings(),
    ],
)
