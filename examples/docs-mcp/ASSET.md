# MCP server: team-docs

Read-only access to the platform team's runbooks and policies. Search before reading.

## Environment assumptions

- The handbook directory is mounted read-only at the path in scope.roots.handbook.
- Runs as a local stdio process launched by the MCP client (Claude Code, Claude Desktop).
- request_doc_review needs REVIEW_API_TOKEN and network access to the review service.

Transport: `stdio`.
The container image switches to streamable-http; see `deploy/`.

## Scope boundaries

Set by the installing team. Tools cannot reach anything outside these.

| Root | Directory |
|---|---|
| `handbook` | `./data` |

| Setting | Value |
|---|---|
| `scope.allow_write` | `false` |
| `scope.allowed_extensions` | `[".md"]` |
| `scope.max_file_bytes` | `200000` |
| `scope.max_results` | `25` |
| `tools.enabled` | `null` |
| `tools.plugins` | `["plugins.py:register"]` |

## Credentials (by reference)

Resolved at load time; values are never stored in config, cards or audit logs.

| Name | Reference |
|---|---|
| `review_api_token` | `${env:REVIEW_API_TOKEN:-demo-review-token}` |

## Expected inputs per tool

### `list_documents`

List documents the server can read, as '<root>/<path>' strings (capped at scope.max_results).

| Input | Type | Required | Default | Description |
|---|---|---|---|---|
| `directory` | string | no | `''` | Root name or '<root>/<subdirectory>' to list. Empty string lists every root. |
| `pattern` | string | no | `'*'` | Glob matched against file names, e.g. '*.md'. |

### `read_document`

Return the full text of one document.

| Input | Type | Required | Default | Description |
|---|---|---|---|---|
| `path` | string | yes |  | Document path written '<root>/<relative path>', e.g. 'docs/guide.md'. Call list_documents to see valid paths. |

### `search_documents`

Find lines containing the query. Returns [{path, line, text}] (capped at scope.max_results).

| Input | Type | Required | Default | Description |
|---|---|---|---|---|
| `query` | string | yes |  | Case-insensitive text to find. Matched literally, not as a regex. |
| `directory` | string | no | `''` | Limit the search to a root or '<root>/<subdirectory>'. Empty searches every root. |

### `request_doc_review`

Ask the document's owners to review it. Returns the review request ID.

| Input | Type | Required | Default | Description |
|---|---|---|---|---|
| `path` | string | yes |  | Document to review, written '<root>/<relative path>'. |
| `note` | string | yes |  | What the reviewer should look at, in one or two sentences. |


## Failure modes

Handled for every server:

- Path outside the configured roots ('..', absolute paths, unknown root, symlink escape): refused with an is_error result naming the roots.
- File extension not in scope.allowed_extensions: refused; such files are also hidden from list and search.
- File larger than scope.max_file_bytes: read or write refused with the size and the limit.
- Document does not exist: refused with 'no document at <path>'.
- write_document while scope.allow_write is false: the tool is not exposed at all.
- Too many matches: list and search stop at scope.max_results.
- Unexpected exception inside a tool: the client gets a generic error (details stay in the server log); the audit log records it as 'error'.

Specific to this server's plugins:

- request_doc_review on a missing document - refused with "no document at <path>".
- Review service rejects the token - the tool errors; the client sees a generic error and the audit log records it.

## Audit bundle

- **Identity acted under:** svc-team-docs-mcp
- **Action log:** `audit/audit.jsonl` (relative to the config file)
- **Record format:** Each record is one JSON line with `ts`, `run_id`, `asset`, `asset_name`, `identity` (principal, source, on_behalf_of), `action`, `outcome`, `data_touched` and `detail` (inputs/outputs truncated, credential values redacted).
- **Data this asset is declared to touch:**
  - files under root `handbook` (`./data`), recorded per call as `handbook/<path>`

