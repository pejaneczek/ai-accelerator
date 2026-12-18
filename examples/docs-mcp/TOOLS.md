# Tools exposed by `team-docs`

## `list_documents`

List documents the server can read, as '<root>/<path>' strings (capped at scope.max_results).

| Input | Type | Required | Default | Description |
|---|---|---|---|---|
| `directory` | string | no | `''` | Root name or '<root>/<subdirectory>' to list. Empty string lists every root. |
| `pattern` | string | no | `'*'` | Glob matched against file names, e.g. '*.md'. |

## `read_document`

Return the full text of one document.

| Input | Type | Required | Default | Description |
|---|---|---|---|---|
| `path` | string | yes |  | Document path written '<root>/<relative path>', e.g. 'docs/guide.md'. Call list_documents to see valid paths. |

## `search_documents`

Find lines containing the query. Returns [{path, line, text}] (capped at scope.max_results).

| Input | Type | Required | Default | Description |
|---|---|---|---|---|
| `query` | string | yes |  | Case-insensitive text to find. Matched literally, not as a regex. |
| `directory` | string | no | `''` | Limit the search to a root or '<root>/<subdirectory>'. Empty searches every root. |

## `request_doc_review`

Ask the document's owners to review it. Returns the review request ID.

| Input | Type | Required | Default | Description |
|---|---|---|---|---|
| `path` | string | yes |  | Document to review, written '<root>/<relative path>'. |
| `note` | string | yes |  | What the reviewer should look at, in one or two sentences. |
