# `agent` configuration

Override any setting with an environment variable: `ACCEL_AGENT__<SECTION>__<KEY>` (e.g. `ACCEL_AGENT__MODEL=claude-sonnet-5-5`). Values are parsed as JSON when possible.

| Setting | Default | Description |
|---|---|---|
| `name` | **required** | Short identifier for the agent; used in logs and eval reports. |
| `description` | `""` | One-line description of what the agent is for. |
| `model` | `"claude-opus-5-5"` | Claude model ID the loop calls. Change it here (or via the eval gate), never in code. |
| `effort` | `"high"` | Thinking depth / token spend (output_config.effort). Lower for simple routing agents. One of: low, medium, high, xhigh, max. |
| `max_tokens` | `16000` | Per-response output ceiling. |
| `max_turns` | `20` | Safety cap on model calls per run; the loop stops with stop_reason 'max_turns'. |
| `fallbacks` | `"default"` | Server-side refusal fallback: 'default', a list like [{model: claude-opus-4-8}], or null to disable. Only sent for models that support it. |
| `system_prompt.template` | `"prompts/system.md"` | Path (relative to the config file) of the system prompt template. Placeholders use {{name}}. |
| `system_prompt.variables` | `{}` | Values substituted into the template's {{placeholders}}. Every placeholder must be set. |
| `tools` | `[]` | Tool definitions: name, description, input_schema (JSON Schema), handler ('module:function' or 'file.py:function' relative to the config), optional strict (bool). |


# `mcp-server` configuration

Override any setting with an environment variable: `ACCEL_MCP__<SECTION>__<KEY>` (e.g. `ACCEL_MCP__SCOPE__ROOTS='{"docs": "/srv/docs"}'`). Values are parsed as JSON when possible.

| Setting | Default | Description |
|---|---|---|
| `name` | `"accelerator-docs"` | Server name shown to MCP clients. |
| `instructions` | `"Read-only access to the documents this team has made available."` | Instructions sent to the client describing what the server is for. |
| `transport` | `"stdio"` | How the server talks to clients. One of: stdio, streamable-http. |
| `scope.roots` | **required** | Mapping of root name -> directory the server may access, e.g. {docs: ./data}. Tool paths are written '<root>/<relative path>'. Relative directories resolve against the config file. |
| `scope.allow_write` | `false` | Expose write_document. Off by default; turning it on is the installing team's decision. |
| `scope.max_file_bytes` | `200000` | Largest file read_document returns or write_document accepts. |
| `scope.allowed_extensions` | `[".md", ".txt", ".json", ".yaml", ".yml", ".csv"]` | File extensions the server will read or write. Everything else is invisible. |
| `scope.max_results` | `50` | Cap on items returned by list_documents and search_documents. |
| `tools.enabled` | `null` | Subset of tool names to expose; null exposes every tool the scope allows. |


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


