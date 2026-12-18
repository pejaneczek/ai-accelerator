# Agent: order-support

Answers order-status and refund questions for a fictional online shop.

## Environment assumptions

- Read access to the orders file at scope.paths.orders (production - the order service export).
- Network access to the refund API, authenticated with credentials.refund_api_token.
- Outbound HTTPS to the Claude API (ANTHROPIC_API_KEY or an `ant auth login` profile).

## Configuration in effect

| Setting | Value |
|---|---|
| `model` | `claude-opus-5-5` |
| `effort` | `medium` |
| `max_tokens` | `16000` |
| `max_turns` | `20` |
| `fallbacks` | `default` |

System prompt: `prompts/system.md` with variables `shop_name`, `escalation_contact`.

## Expected inputs

A customer message in plain text about one order, usually including an order ID like NW-10001: status questions and refund requests. Address changes, cancellations and anything unrelated to orders are out of scope and get redirected to the escalation contact.


### Tools

| Tool | Enabled | Inputs | Description |
|---|---|---|---|
| `lookup_order` | yes | `order_id`*: Order ID, e.g. NW-10001 | Look up one order by its ID (format NW-12345). Returns status, items, total and order date, or an error if the order does not exist. |
| `create_refund_request` | yes | `order_id`*: Order ID<br>`reason`*: Customer's reason, in one sentence | Open a refund request for a delivered order. Only call this after confirming the order exists, is delivered, and is inside the refund window. |

`*` = required.

## Scope

- **Allowed tools:** `lookup_order`, `create_refund_request`
- **Paths:** `orders` → `./data/orders.json`
- **Params:** `refund_window_days` = `30`

## Credentials (by reference)

Resolved at load time; values are never stored in config, cards or audit logs.

| Name | Reference |
|---|---|
| `refund_api_token` | `${env:NW_REFUND_API_TOKEN:-demo-refund-token}` |

## Serving

`accelerator agent serve` exposes `GET /healthz`, `GET /readyz` and `POST /v1/run` on port 8080. Callers authenticate with a bearer token: `${env:AGENT_SERVICE_TOKEN:-}`.
Limits: 20000 input characters, 8 concurrent runs per process.

## Failure modes

Handled by the loop for every agent:

- Tool raises an exception: the error is returned to the model as an is_error tool result; the run continues.
- Tool input fails its JSON schema: the handler is not called; the validation error goes back to the model.
- Model calls a tool that is unknown or outside scope.allowed_tools: refused with an is_error result, audited as 'denied'.
- Model refuses (stop_reason 'refusal'): the run stops; with fallbacks enabled the API first retries on the fallback model.
- Output hits max_tokens: the run stops with stop_reason 'max_tokens'.
- Server tool pauses (stop_reason 'pause_turn'): the loop re-sends to continue.
- Runaway loop: stops after max_turns model calls with stop_reason 'max_turns'.
- API errors (rate limit, overload, network): retried by the SDK, then raised to the caller and audited as an error.

Specific to this agent:

- Unknown order ID - lookup_order errors; the agent asks the customer to check the ID.
- Refund outside the window or for an undelivered order - create_refund_request refuses even if the model asks; the agent explains the policy.
- Orders file missing or unreadable - tool error; the agent apologizes and points to the escalation contact.

## Eval that defines working

Suite: `../support-agent-evals/suite.yaml`

- 7 cases, 4 rubric criteria, suite hash `acb5a2b064614e73`
- **No baseline pinned yet.** The deployment gate will fail until one is.

## Audit bundle

- **Identity acted under:** svc-order-support
- **Action log:** `audit/audit.jsonl` (relative to the config file)
- **Record format:** Each record is one JSON line with `ts`, `run_id`, `asset`, `asset_name`, `identity` (principal, source, on_behalf_of), `action`, `outcome`, `data_touched` and `detail` (inputs/outputs truncated, credential values redacted).
- **Data this asset is declared to touch:**
  - orders.json, one record per lookup (recorded as orders.json#<order id>)
  - Refund API - POST /refunds when a refund request is opened

