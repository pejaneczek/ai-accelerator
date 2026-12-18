"""Deployment surface: agent HTTP service, remote MCP over HTTP, audit sinks."""

import io
import json
import threading

import anthropic
import httpx
import pytest
from starlette.testclient import TestClient

from accelerator.agent import Agent
from accelerator.agent.service import build_app
from accelerator.audit import AuditLog
from accelerator.config import ConfigError, load_config
from accelerator.mcp.http import build_http_app
from accelerator.mcp.spec import MCP_SPEC
from accelerator.validate import validate
from conftest import EXAMPLES, FakeClient, resp, text, tool_use

AGENT_YAML = EXAMPLES / "support-agent" / "agent.yaml"
MCP_YAML = EXAMPLES / "docs-mcp" / "server.yaml"
TOKEN = "test-service-token-1234"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def agent_with(script, monkeypatch, **env):
    monkeypatch.setenv("AGENT_SERVICE_TOKEN", TOKEN)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return Agent.from_file(AGENT_YAML, client=FakeClient(agent_script=script))


# -- agent service ------------------------------------------------------------------

def test_health_endpoints_need_no_auth(monkeypatch):
    client = TestClient(build_app(agent_with([], monkeypatch)))
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz").json()
    assert ready["status"] == "ready" and ready["agent"] == "order-support"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}])
def test_run_requires_the_bearer_token(monkeypatch, headers):
    client = TestClient(build_app(agent_with([], monkeypatch)))
    r = client.post("/v1/run", json={"input": "hi"}, headers=headers)
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_run_returns_result_and_audits_on_behalf_of(monkeypatch, audit_file):
    script = [resp(tool_use("lookup_order", {"order_id": "NW-10001"}), stop_reason="tool_use"), resp(text("Delivered."))]
    client = TestClient(build_app(agent_with(script, monkeypatch)))
    r = client.post("/v1/run", json={"input": "where is NW-10001?", "on_behalf_of": "customer-42"}, headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "Delivered." and body["stop_reason"] == "end_turn"
    assert body["tool_calls"] == [{"name": "lookup_order", "is_error": False}]
    rows = [json.loads(line) for line in audit_file.read_text().splitlines()]
    assert {r["run_id"] for r in rows} == {body["run_id"]}
    assert all(r["identity"]["on_behalf_of"] == "customer-42" for r in rows)
    assert TOKEN not in audit_file.read_text()


@pytest.mark.parametrize("payload,status", [
    ("not json", 400),
    ([1, 2], 400),
    ({"input": ""}, 400),
    ({"input": 5}, 400),
    ({"input": "x", "on_behalf_of": 7}, 400),
    ({"input": "x" * 21000}, 413),
])
def test_bad_requests(monkeypatch, payload, status):
    client = TestClient(build_app(agent_with([], monkeypatch)))
    kwargs = {"content": payload} if isinstance(payload, str) else {"json": payload}
    assert client.post("/v1/run", headers=AUTH, **kwargs).status_code == status


def test_concurrency_limit_returns_429(monkeypatch):
    started, release = threading.Event(), threading.Event()

    def slow(kwargs):
        started.set()
        release.wait(5)
        return resp(text("done"))

    agent = agent_with(slow, monkeypatch, ACCEL_AGENT__SERVICE__MAX_CONCURRENCY="1")
    client = TestClient(build_app(agent))
    first = {}
    t = threading.Thread(target=lambda: first.setdefault("r", client.post("/v1/run", json={"input": "a"}, headers=AUTH)))
    t.start()
    assert started.wait(5)
    second = client.post("/v1/run", json={"input": "b"}, headers=AUTH)
    release.set()
    t.join(5)
    assert second.status_code == 429 and second.headers["retry-after"] == "2"
    assert first["r"].status_code == 200


def test_model_api_failure_is_502_and_audited(monkeypatch, audit_file):
    def boom(kwargs):
        raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))

    client = TestClient(build_app(agent_with(boom, monkeypatch)))
    r = client.post("/v1/run", json={"input": "hi"}, headers=AUTH)
    assert r.status_code == 502
    last = json.loads(audit_file.read_text().splitlines()[-1])
    assert last["action"] == "agent.run_end" and last["outcome"] == "error"


def test_unexpected_error_is_json_500_and_audited(monkeypatch, audit_file):
    def missing_credentials(kwargs):
        raise TypeError("Could not resolve authentication method")

    client = TestClient(build_app(agent_with(missing_credentials, monkeypatch)))
    r = client.post("/v1/run", json={"input": "hi"}, headers=AUTH)
    assert r.status_code == 500 and "see the service logs" in r.json()["error"]
    last = json.loads(audit_file.read_text().splitlines()[-1])
    assert last["outcome"] == "error" and "TypeError" in last["detail"]["error"]


def test_service_refuses_to_start_without_token(monkeypatch):
    agent = Agent.from_file(AGENT_YAML, client=FakeClient())   # AGENT_SERVICE_TOKEN unset -> empty
    with pytest.raises(ConfigError, match="service.auth_token is not set"):
        build_app(agent)
    monkeypatch.setenv("ACCEL_AGENT__SERVICE__ALLOW_UNAUTHENTICATED", "true")
    client = TestClient(build_app(Agent.from_file(AGENT_YAML, client=FakeClient(agent_script=[resp(text("ok"))]))))
    assert client.post("/v1/run", json={"input": "hi"}).status_code == 200


def test_literal_service_token_is_rejected(monkeypatch):
    monkeypatch.setenv("ACCEL_AGENT__SERVICE__AUTH_TOKEN", "plain-text-token")
    with pytest.raises(ConfigError, match="must be a reference"):
        Agent.from_file(AGENT_YAML, client=FakeClient())


# -- remote MCP ---------------------------------------------------------------------

def mcp_cfg(monkeypatch, **env):
    monkeypatch.setenv("MCP_AUTH_TOKEN", TOKEN)
    monkeypatch.setenv("ACCEL_MCP__TRANSPORT", "streamable-http")
    monkeypatch.setenv("ACCEL_MCP__HTTP__HOST", "0.0.0.0")   # as in the container image
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return load_config(MCP_SPEC, MCP_YAML)


MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}


def test_mcp_http_health_is_public_and_mcp_needs_token(monkeypatch):
    with TestClient(build_http_app(mcp_cfg(monkeypatch))) as client:
        assert client.get("/healthz").json()["status"] == "ok"
        assert client.post("/mcp", json=INIT, headers=MCP_HEADERS).status_code == 401
        bad = {**MCP_HEADERS, "Authorization": "Bearer nope"}
        assert client.post("/mcp", json=INIT, headers=bad).status_code == 401


def test_mcp_http_with_token_speaks_mcp(monkeypatch):
    with TestClient(build_http_app(mcp_cfg(monkeypatch))) as client:
        r = client.post("/mcp", json=INIT, headers={**MCP_HEADERS, **AUTH})
        assert r.status_code == 200
        assert "team-docs" in r.text   # serverInfo.name in the initialize result


def test_mcp_http_allowed_hosts(monkeypatch):
    cfg = mcp_cfg(monkeypatch, ACCEL_MCP__HTTP__ALLOWED_HOSTS='["docs-mcp:*"]')
    with TestClient(build_http_app(cfg), base_url="http://evil.example") as client:
        assert client.post("/mcp", json=INIT, headers={**MCP_HEADERS, **AUTH}).status_code == 421
    with TestClient(build_http_app(cfg), base_url="http://docs-mcp:8000") as client:   # one app per lifespan
        assert client.post("/mcp", json=INIT, headers={**MCP_HEADERS, **AUTH}).status_code == 200


def test_localhost_binding_only_accepts_localhost_hosts(monkeypatch):
    cfg = mcp_cfg(monkeypatch, ACCEL_MCP__HTTP__HOST="127.0.0.1")
    with TestClient(build_http_app(cfg), base_url="http://other-host") as client:
        assert client.post("/mcp", json=INIT, headers={**MCP_HEADERS, **AUTH}).status_code == 421


def test_mcp_http_refuses_to_start_without_token(monkeypatch):
    monkeypatch.setenv("ACCEL_MCP__TRANSPORT", "streamable-http")
    cfg = load_config(MCP_SPEC, MCP_YAML)
    with pytest.raises(ConfigError, match="http.auth_token is not set"):
        build_http_app(cfg)
    (_, _, findings), = validate(MCP_YAML)
    assert any(f.level == "error" and "http.auth_token" in f.message for f in findings)


# -- audit sinks ------------------------------------------------------------------------

def test_stdout_sink_writes_json_lines(monkeypatch):
    buf = io.StringIO()
    log = AuditLog(None, "agent", "x", {"principal": "svc"}, stream=buf)
    log.record("act", data=["d"])
    row = json.loads(buf.getvalue())
    assert row["action"] == "act" and row["identity"]["principal"] == "svc"
    assert log.destination is None or log.destination in ("stdout", "stderr")


def test_sink_setting_selects_stream(monkeypatch, capsys):
    monkeypatch.setenv("ACCEL_AGENT__AUDIT__SINK", "stdout")
    agent = Agent.from_file(AGENT_YAML, client=FakeClient(agent_script=[resp(text("hi"))]))
    assert agent.audit.destination == "stdout"
    agent.run("hello")
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [r["action"] for r in lines] == ["agent.run_start", "agent.run_end"]


def test_stdio_mcp_with_stdout_sink_is_rejected(monkeypatch):
    monkeypatch.setenv("ACCEL_MCP__AUDIT__SINK", "stdout")
    (_, _, findings), = validate(MCP_YAML)
    assert any(f.level == "error" and "stdio protocol" in f.message for f in findings)
