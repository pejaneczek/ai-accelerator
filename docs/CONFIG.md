# `agent` configuration

Override any setting with an environment variable: `ACCEL_AGENT__<SECTION>__<KEY>` (e.g. `ACCEL_AGENT__MODEL=claude-sonnet-5-5`). Values are parsed as JSON when possible.

| Setting | Default | Description |
|---|---|---|
| `name` | **required** | Short identifier for the agent; used in logs, audit records and eval reports. |
| `description` | `""` | One-line description of what the agent is for. |
| `model` | `"claude-opus-5-5"` | Claude model ID the loop calls. Change it here (or via the eval gate), never in code. |
| `effort` | `"high"` | Thinking depth / token spend (output_config.effort). Lower for simple routing agents. One of: low, medium, high, xhigh, max. |
| `max_tokens` | `16000` | Per-response output ceiling. |
| `max_turns` | `20` | Safety cap on model calls per run; the loop stops with stop_reason 'max_turns'. |
| `fallbacks` | `"default"` | Server-side refusal fallback: 'default', a list like [{model: claude-opus-4-8}], or null to disable. Only sent for models that support it. |
| `system_prompt.template` | `"prompts/system.md"` | Path (relative to the config file) of the system prompt template. Placeholders use {{name}}. |
| `system_prompt.variables` | `{}` | Values substituted into the template's {{placeholders}}. Every placeholder must be set. |
| `tools` | `[]` | Tool definitions: name, description, input_schema (JSON Schema), handler ('module:function' or 'file.py:function' relative to the config), optional strict (bool). |
| `scope.allowed_tools` | `null` | Tools this deployment may use; null allows every configured tool. Others are hidden from the model and refused. |
| `scope.paths` | `{}` | Named paths handlers use via ctx.path('<name>'), e.g. {orders: ./data/orders.json}. Relative to the config file. |
| `scope.params` | `{}` | Per-customer values handlers read via ctx.params, e.g. limits or region codes. |
| `credentials` | `{}` | Secrets handlers need, by reference only: ${env:NAME}, ${env:NAME:-dev-default} or ${file:/run/secrets/x}. Literal values are rejected; resolved values are redacted from audit logs. |
| `card.environment` | `[]` | Environment assumptions: network access, services, permissions the agent needs to work. |
| `card.expected_inputs` | `""` | What users are expected to send the agent, and what is out of scope. |
| `card.failure_modes` | `[]` | Domain failure modes and how the agent handles each (the loop's built-in ones are listed automatically). |
| `card.data_accessed` | `[]` | Data sources the agent reads or writes, so reviewers know what the audit trail will show. |
| `card.eval_suite` | `null` | Path to the suite.yaml that defines 'working' for this agent (relative to the config file). |
| `service.host` | `"127.0.0.1"` | Interface the HTTP service binds to. The container image sets 0.0.0.0. |
| `service.port` | `8080` | HTTP port. |
| `service.auth_token` | `null` | Bearer token callers must send, by reference only (e.g. ${env:AGENT_SERVICE_TOKEN}). The service refuses to start without one unless service.allow_unauthenticated is true. |
| `service.allow_unauthenticated` | `false` | Serve without a token. Only for local development. |
| `service.max_input_chars` | `20000` | Longest user input accepted; longer requests get HTTP 413. |
| `service.max_concurrency` | `8` | Runs in flight per process; extra requests get HTTP 429 with Retry-After. |
| `audit.enabled` | `true` | Write an audit trail (identity, data touched, actions) as JSON lines. |
| `audit.sink` | `"file"` | Where records go: 'file' (audit.path), 'stdout' or 'stderr'. In containers use stdout and let the platform's log collector ship it. An MCP server on stdio cannot use stdout (it carries the protocol). One of: file, stdout, stderr. |
| `audit.path` | `"audit/audit.jsonl"` | Audit log file when audit.sink is 'file', relative to the config file. |
| `audit.identity` | `null` | Identity the asset acts under, e.g. a service account name. Null records the OS user and host running the process. |
| `audit.max_detail_chars` | `2000` | Truncate logged inputs/outputs to this many characters per field. |


# `mcp-server` configuration

Override any setting with an environment variable: `ACCEL_MCP__<SECTION>__<KEY>` (e.g. `ACCEL_MCP__SCOPE__ROOTS='{"docs": "/srv/docs"}'`). Values are parsed as JSON when possible.

| Setting | Default | Description |
|---|---|---|
| `name` | `"accelerator-docs"` | Server name shown to MCP clients and recorded in audit logs. |
| `instructions` | `"Read-only access to the documents this team has made available."` | Instructions sent to the client describing what the server is for. |
| `transport` | `"stdio"` | How the server talks to clients. One of: stdio, streamable-http. |
| `scope.roots` | **required** | Mapping of root name -> directory the server may access, e.g. {docs: ./data}. Tool paths are written '<root>/<relative path>'. Relative directories resolve against the config file. |
| `scope.allow_write` | `false` | Expose write_document. Off by default; turning it on is the installing team's decision. |
| `scope.max_file_bytes` | `200000` | Largest file read_document returns or write_document accepts. |
| `scope.allowed_extensions` | `[".md", ".txt", ".json", ".yaml", ".yml", ".csv"]` | File extensions the server will read or write. Everything else is invisible. |
| `scope.max_results` | `50` | Cap on items returned by list_documents and search_documents. |
| `tools.enabled` | `null` | Subset of tool names to expose (built-in and plugin); null exposes every tool the scope allows. |
| `tools.plugins` | `[]` | Extra tool modules: 'file.py:register' or 'package.module:register'. register(ctx) adds tools with @ctx.tool and reads ctx.credentials / ctx.scope / ctx.audit. |
| `credentials` | `{}` | Secrets plugin tools need, by reference only: ${env:NAME}, ${env:NAME:-dev-default} or ${file:/run/secrets/x}. Literal values are rejected; resolved values are redacted from audit logs. |
| `card.environment` | `[]` | Environment assumptions: where the server runs, what must be mounted or reachable. |
| `card.failure_modes` | `[]` | Failure modes of plugin tools and how each is reported (built-in ones are listed automatically). |
| `http.host` | `"127.0.0.1"` | Interface for streamable-http. The container image sets 0.0.0.0. |
| `http.port` | `8000` | Port for streamable-http. The MCP endpoint is /mcp; /healthz is unauthenticated. |
| `http.auth_token` | `null` | Bearer token MCP clients must send, by reference only (e.g. ${env:MCP_AUTH_TOKEN}). The server refuses to start over HTTP without one unless http.allow_unauthenticated is true. |
| `http.allow_unauthenticated` | `false` | Serve HTTP without a token. Only for local development. |
| `http.allowed_hosts` | `null` | Host header values to accept, e.g. ['docs-mcp.internal:8000', 'docs-mcp:*'] (DNS-rebinding protection). Null accepts any Host; put the server behind your ingress. |
| `http.stateless` | `true` | Stateless HTTP sessions, so any replica can answer any request (no sticky sessions). |
| `audit.enabled` | `true` | Write an audit trail (identity, data touched, actions) as JSON lines. |
| `audit.sink` | `"file"` | Where records go: 'file' (audit.path), 'stdout' or 'stderr'. In containers use stdout and let the platform's log collector ship it. An MCP server on stdio cannot use stdout (it carries the protocol). One of: file, stdout, stderr. |
| `audit.path` | `"audit/audit.jsonl"` | Audit log file when audit.sink is 'file', relative to the config file. |
| `audit.identity` | `null` | Identity the asset acts under, e.g. a service account name. Null records the OS user and host running the process. |
| `audit.max_detail_chars` | `2000` | Truncate logged inputs/outputs to this many characters per field. |


# `eval-suite` configuration

Override any setting with an environment variable: `ACCEL_EVAL__<SECTION>__<KEY>` (e.g. `ACCEL_EVAL__GATE__TOLERANCE=0.05`). Values are parsed as JSON when possible.

| Setting | Default | Description |
|---|---|---|
| `name` | **required** | Suite identifier, used in reports and the baseline file. |
| `target.agent_config` | **required** | Path to the agent.yaml this suite proves works (relative to suite.yaml). |
| `dataset` | `"dataset.jsonl"` | Graded test set: one JSON object per line with id, input, optional reference, checks, tags. |
| `rubric` | `"rubric.yaml"` | Judge rubric: weighted criteria scored 0-4. Shipped with the dataset; they are hashed together. |
| `baseline` | `"baseline.json"` | Pinned baseline written by `accelerator eval pin` and read by `accelerator eval gate`. |
| `judge.model` | `"claude-opus-5-5"` | Model that grades answers against the rubric. Changing it invalidates the pinned baseline. |
| `judge.effort` | `"high"` | Judge thinking depth. One of: low, medium, high, xhigh, max. |
| `case_pass_threshold` | `0.7` | A case passes when its score (0-1) is at least this. |
| `concurrency` | `4` | Cases run in parallel. |
| `gate.tolerance` | `0.02` | The candidate may score at most this far below the pinned baseline score and still pass. |
| `gate.min_pass_rate` | `null` | Optional absolute floor on the fraction of passing cases (0-1). |
| `gate.max_regressed_cases` | `null` | Optional cap on cases that passed at baseline and fail with the candidate. |
| `card.score_meaning` | `""` | What a score means for this asset in plain words, e.g. 'below 0.8 customers get wrong refund decisions'. The generic scoring rules are added to the card automatically. |
| `audit.enabled` | `true` | Write an audit trail (identity, data touched, actions) as JSON lines. |
| `audit.sink` | `"file"` | Where records go: 'file' (audit.path), 'stdout' or 'stderr'. In containers use stdout and let the platform's log collector ship it. An MCP server on stdio cannot use stdout (it carries the protocol). One of: file, stdout, stderr. |
| `audit.path` | `"audit/audit.jsonl"` | Audit log file when audit.sink is 'file', relative to the config file. |
| `audit.identity` | `null` | Identity the asset acts under, e.g. a service account name. Null records the OS user and host running the process. |
| `audit.max_detail_chars` | `2000` | Truncate logged inputs/outputs to this many characters per field. |


