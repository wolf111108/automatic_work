"""Exercise real composition roots and HTTP serialization with no external calls."""

import json
import sys

import httpx
import pytest
from draft_helpers import POLICIES, URL, install_fetch_mocks, research_reply, script
from fastapi.testclient import TestClient

from automatic_work.api import create_app
from automatic_work.cli import main
from automatic_work.errors import WorkflowError
from automatic_work.providers import ChatRequest, DeepSeekProvider, ProviderCallError


def environment(monkeypatch):
    values = {
        "AW_ENVIRONMENT": "draft",
        "AW_RESEARCH_MODE": "real",
        "AW_VERIFICATION_MODE": "real",
        "AW_SCRIPT_MODE": "real",
        "AW_LLM_PROVIDER": "deepseek",
        "AW_LLM_MODEL": "test-model",
        "AW_LLM_BASE_URL": "https://api.deepseek.com/v1",
        "DEEPSEEK_API_KEY": "test-key-not-real",
        "AW_LLM_PRICES_JSON": json.dumps({"test-model": {"input": "1", "output": "2"}}),
        "AW_SOURCE_POLICIES_JSON": json.dumps(POLICIES),
        "AW_CONTENT_BUDGET_MINOR": "500",
        "AW_DAILY_BUDGET_MINOR": "1000",
        "AW_CALL_RESERVATION_MINOR": "5",
        "AW_TOOL_MAX_COST_MINOR": "500",
        "AW_TOOL_MAX_CALLS": "8",
        "AW_API_TOKEN": "local-test-token",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return values


def model_transport(monkeypatch):
    calls = []

    def post(url, **kw):
        assert url == "https://api.deepseek.com/v1/chat/completions"
        assert kw["headers"]["Authorization"] == "Bearer test-key-not-real"
        assert kw["follow_redirects"] is False
        body = kw["json"]
        assert body["model"] == "test-model"
        content = (
            research_reply()
            if "research assistant" in body["messages"][0]["content"]
            else json.dumps(script(cid="claim-1"), ensure_ascii=False)
        )
        calls.append(body)
        return httpx.Response(
            200,
            json={
                "id": f"model-job-{len(calls)}",
                "model": "test-model",
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    monkeypatch.setattr(httpx, "post", post)
    return calls


def test_default_http_factory_reads_env_builds_provider_and_completes_chain(tmp_path, monkeypatch):
    environment(monkeypatch)
    install_fetch_mocks(monkeypatch)
    calls = model_transport(monkeypatch)
    app = create_app(tmp_path / "api")
    client = TestClient(app)
    assert client.get("/healthz").json()["environment"] == "draft"
    assert client.get("/stages").status_code == 401
    auth = {"Authorization": "Bearer local-test-token"}
    r = client.post(
        "/runs",
        headers=auth,
        json={"schedule_key": "api-live-shape", "topic": "样本调查", "sources": [URL]},
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    for _ in range(4):
        response = client.post(f"/runs/{run_id}/advance", headers=auth)
        assert response.status_code == 200
    assert response.json()["status"] == "completed", response.json()
    assert len(calls) == 2
    audits = client.get(f"/provider-calls?run_id={run_id}", headers=auth).json()
    assert len(audits) == 2 and sum(a["cost_minor"] for a in audits) == 2
    assert all(a["cost_status"] == "estimated" for a in audits)
    assert "test-key-not-real" not in json.dumps(response.json())
    restarted = TestClient(create_app(tmp_path / "api"))
    assert restarted.get(f"/runs/{run_id}", headers=auth).json()["status"] == "completed"
    # Executing the same request again reuses registered outputs, not the model.
    restarted.post(f"/runs/{run_id}/advance", headers=auth)
    assert len(calls) == 2


def test_default_cli_reads_env_and_builds_provider_without_adapter_injection(
    tmp_path, monkeypatch, capsys
):
    environment(monkeypatch)
    install_fetch_mocks(monkeypatch)
    calls = model_transport(monkeypatch)
    argv = [
        "automatic-work",
        "--data-dir",
        str(tmp_path / "cli"),
        "draft",
        "--key",
        "cli-probe",
        "--topic",
        "样本调查",
        "--source",
        URL,
    ]
    monkeypatch.setattr(sys, "argv", argv)
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "completed", result
    main()
    repeated = json.loads(capsys.readouterr().out)
    assert repeated["run_id"] == result["run_id"] and len(calls) == 2
    assert "test-key-not-real" not in json.dumps(result)


def test_missing_model_key_fails_before_network(tmp_path, monkeypatch):
    environment(monkeypatch)
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    with pytest.raises(WorkflowError, match="not set"):
        create_app(tmp_path / "api")


def test_unknown_price_prevents_live_post(tmp_path, monkeypatch):
    environment(monkeypatch)
    monkeypatch.setenv("AW_LLM_PRICES_JSON", "{}")
    install_fetch_mocks(monkeypatch)
    calls = model_transport(monkeypatch)
    app = create_app(tmp_path / "api")
    e = app.state.engine
    from automatic_work.engine import RunInput

    out = e.draft(RunInput(schedule_key="unpriced", topic="调查", sources=[URL]))
    assert out["stages"][1]["error"] == "E_PRICING_UNCONFIGURED"
    assert not calls


def provider():
    return DeepSeekProvider("m", "test-key", prices={"m": {"input": "1", "output": "1"}})


@pytest.mark.parametrize("status", [500, 502, 503])
def test_billable_http_errors_are_not_blindly_retried(monkeypatch, status):
    seen = []

    def post(*a, **k):
        seen.append(1)
        return httpx.Response(status)

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(ProviderCallError):
        provider().complete(ChatRequest("json", "data"))
    assert len(seen) == 1


def test_timeout_is_unknown_and_sent_once(monkeypatch):
    seen = []

    def post(*a, **k):
        seen.append(1)
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(ProviderCallError):
        provider().complete(ChatRequest("json", "data"))
    assert len(seen) == 1


def test_missing_usage_is_unknown_and_small_positive_cost_rounds_up(monkeypatch):
    body = {"id": "x", "choices": [{"message": {"content": "{}"}}]}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(200, json=body))
    assert provider().complete(ChatRequest("json", "data")).cost_status == "unknown"
    body["usage"] = {"prompt_tokens": 1, "completion_tokens": 1}
    response = provider().complete(ChatRequest("json", "data"))
    assert response.cost_minor == 1 and response.cost_status == "estimated"


def test_compose_passes_config_without_mounting_secrets_or_docker_socket():
    from pathlib import Path

    text = Path("compose.yaml").read_text()
    for name in (
        "AW_ENVIRONMENT",
        "AW_RESEARCH_MODE",
        "AW_VERIFICATION_MODE",
        "AW_SCRIPT_MODE",
        "AW_LLM_PROVIDER",
        "AW_LLM_PRICES_JSON",
        "AW_SOURCE_POLICIES_JSON",
        "DEEPSEEK_API_KEY",
    ):
        assert name + ":" in text
    assert "127.0.0.1:8000:8000" in text
    assert "docker.sock" not in text
    assert "env_file:" not in text  # do not also disclose the n8n encryption key to the API


def test_cli_export_uses_same_bytes_without_model_key(tmp_path, monkeypatch, capsys):
    environment(monkeypatch)
    install_fetch_mocks(monkeypatch)
    model_transport(monkeypatch)
    data = tmp_path / "cli"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "automatic-work",
            "--data-dir",
            str(data),
            "draft",
            "--key",
            "export",
            "--topic",
            "调查",
            "--source",
            URL,
        ],
    )
    main()
    result = json.loads(capsys.readouterr().out)
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    dest = tmp_path / "output"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "automatic-work",
            "--data-dir",
            str(data),
            "export-script",
            result["run_id"],
            "--output",
            str(dest),
        ],
    )
    main()
    exported = json.loads(capsys.readouterr().out)
    assert len(exported["files"]) == 2
    assert (dest / "script.md").read_text().startswith("# 资料解读")
    with pytest.raises(SystemExit):
        main()
    assert "E_OUTPUT_EXISTS" in capsys.readouterr().out
