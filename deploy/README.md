# Deploying assets as containers

One runtime image serves every asset type. Each team ships its asset (YAML, prompts, handlers, data) in its own
image built on top of it, and configures it per environment with environment variables.

```
ghcr.io/<owner>/ai-accelerator:<tag>          runtime: the accelerator package, non-root, no assets
        └─ registry.example.com/order-support:1.4.0     + examples/support-agent at /assets
        └─ registry.example.com/team-docs:2.0.1         + examples/docs-mcp at /assets
```

| What runs | Command | Port | Endpoints |
|---|---|---|---|
| Agent | `agent serve /assets/agent.yaml` | 8080 | `GET /healthz`, `GET /readyz`, `POST /v1/run` |
| MCP server | `mcp serve /assets/server.yaml` | 8000 | `GET /healthz`, `/mcp` (streamable HTTP) |

## What the image sets by default

| Variable | Value | Why |
|---|---|---|
| `ACCEL_AGENT__SERVICE__HOST`, `ACCEL_MCP__HTTP__HOST` | `0.0.0.0` | reachable from outside the container |
| `ACCEL_MCP__TRANSPORT` | `streamable-http` | remote MCP instead of stdio |
| `ACCEL_*__AUDIT__SINK` | `stdout` | audit records go to the platform's log collector, not a file the container loses |
| `HEALTH_PORT` | `8080` | Docker `HEALTHCHECK` target; set `8000` for MCP containers |

The image runs as UID 10001 and works with a read-only root filesystem.

## Secrets

Secrets never go in YAML, env files or images. Configs hold references, and the platform injects the values:

| Secret | Used by | Referenced as |
|---|---|---|
| `ANTHROPIC_API_KEY` | agent (model calls) | read by the Anthropic SDK |
| `AGENT_SERVICE_TOKEN` | agent: bearer token callers send | `service.auth_token: ${env:AGENT_SERVICE_TOKEN}` |
| `MCP_AUTH_TOKEN` | MCP server: bearer token clients send | `http.auth_token: ${env:MCP_AUTH_TOKEN}` |
| asset credentials, e.g. `NW_REFUND_API_TOKEN` | tool handlers / plugins | `credentials: {refund_api_token: ${env:NW_REFUND_API_TOKEN}}` |

The agent service and a remote MCP server **refuse to start without a token**. The only exception is setting
`allow_unauthenticated: true`, which is for local development.

## Environments

[`env/staging.env`](env/staging.env) and [`env/production.env`](env/production.env) hold the non-secret differences
between environments: model, service identity, concurrency, allowed hosts. Compose loads them with `env_file`, and
Kubernetes turns them into a ConfigMap (`configMapGenerator` in [`kubernetes/kustomization.yaml`](kubernetes/kustomization.yaml)).

## 1. Run locally with Docker Compose

```bash
export ANTHROPIC_API_KEY=...                                     # needed for /v1/run
export AGENT_SERVICE_TOKEN=$(openssl rand -hex 24) MCP_AUTH_TOKEN=$(openssl rand -hex 24)
docker compose -f deploy/compose.yaml up --build

curl -s localhost:8080/readyz
curl -s -X POST localhost:8080/v1/run \
  -H "Authorization: Bearer $AGENT_SERVICE_TOKEN" -H 'content-type: application/json' \
  -d '{"input": "Where is my order NW-10001?", "on_behalf_of": "ticket-1042"}'

docker compose -f deploy/compose.yaml logs order-support | grep '"action"'    # the audit trail
```

Connect an MCP client to `http://localhost:8000/mcp` with header `Authorization: Bearer $MCP_AUTH_TOKEN`.

## 2. Build a team's image

```bash
docker build -f deploy/Dockerfile.asset \
  --build-arg BASE_IMAGE=ghcr.io/<owner>/ai-accelerator:v0.2.0 \
  --build-arg ASSET_DIR=examples/support-agent \
  -t registry.example.com/order-support:1.4.0 .
docker push registry.example.com/order-support:1.4.0
```

Pin `BASE_IMAGE` to a version tag in production. The runtime image is published to GHCR by
[`.github/workflows/image.yml`](../.github/workflows/image.yml) on every push to `main` and every `v*` tag.

## 3. Deploy to Kubernetes

```bash
kubectl create namespace ai-assets
kubectl -n ai-assets create secret generic order-support-secrets \
  --from-literal=ANTHROPIC_API_KEY=... --from-literal=AGENT_SERVICE_TOKEN=... --from-literal=NW_REFUND_API_TOKEN=...
kubectl -n ai-assets create secret generic team-docs-secrets \
  --from-literal=MCP_AUTH_TOKEN=... --from-literal=REVIEW_API_TOKEN=...
# set your image names in kubernetes/order-support.yaml and kubernetes/team-docs.yaml, then:
kubectl apply -k deploy/kubernetes
```

In production, use your secret manager's operator (External Secrets, Vault, the cloud provider's CSI driver) instead
of `create secret --from-literal`. The manifests run non-root with a read-only root filesystem and all capabilities
dropped. Readiness uses `/readyz` for agents and `/healthz` for MCP servers.

The MCP server runs with `http.stateless: true`, so any replica can answer any request. Set `http.allowed_hosts` to the
Host names clients use (done in `production.env`) so the server rejects DNS-rebinding requests.

The same image and env files work on Cloud Run, ECS or Azure Container Apps: run the image, pass the env file as
environment variables, inject the secrets, and point the health check at `/healthz`.

## 4. Promote a new model

[`.github/workflows/promote-model.yml`](../.github/workflows/promote-model.yml) (run by hand):

1. **gate:** runs the eval suite on the candidate model against the pinned baseline. It stops here if the gate fails.
2. **propose:** sets `ACCEL_AGENT__MODEL` in `deploy/env/production.env`, re-pins `baseline.json` from the gate
   report, and opens a pull request.
3. **You merge the PR.** That's the deployment decision. Your CD (Argo CD, Flux, a `kubectl apply -k` job)
   rolls out the new ConfigMap, and the pods restart with the new model.

Setup: add the `ANTHROPIC_API_KEY` repository secret and enable *Settings → Actions → General → Allow GitHub Actions
to create and approve pull requests*. To require a human approval before the PR is opened, add required reviewers to
the `production` environment. A PR opened by `GITHUB_TOKEN` doesn't trigger other workflows, so re-run CI on it by
hand or use a GitHub App token.

Because `configMapGenerator` adds a content hash to the ConfigMap name, changing `production.env` changes the
pod template, and Kubernetes rolls the pods out.

## Logs and audit

Containers write two streams:

- **stdout:** audit records, one JSON object per line, each with `"action"`. Route them to your audit store.
- **stderr:** service logs (requests, errors, tracebacks).

A run's records share a `run_id`, which `POST /v1/run` also returns, so you can trace one request across the service
response and the audit trail.
