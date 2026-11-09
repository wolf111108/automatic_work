from pathlib import Path

import pytest
from conftest import task_for
from fastapi.testclient import TestClient
from pydantic import ValidationError

from automatic_work.api import create_app
from automatic_work.contracts import Money, StageResult, TaskRequest
from automatic_work.payloads import PAYLOAD_MODELS
from automatic_work.stages import STAGES


@pytest.mark.parametrize("value", [-1, True, 1.2, "10"])
def test_money_requires_nonnegative_integer(value):
    with pytest.raises(ValidationError):
        Money(amount_minor=value)


def test_timestamp_requires_timezone(engine, run_id):
    data = task_for(engine, run_id, "WF00")["request"]
    data["deadline_at"] = "2030-01-01T00:00:00"
    with pytest.raises(ValidationError):
        TaskRequest.model_validate(data)


def test_unknown_cost_and_waiting_cannot_be_misreported(engine, run_id):
    engine.advance(run_id)
    data = task_for(engine, run_id, "WF00")["result"]
    data["cost_status"] = "unknown"
    with pytest.raises(ValidationError, match="unknown cost"):
        StageResult.model_validate(data)
    data["cost"] = None
    data["result_status"] = "waiting"
    with pytest.raises(ValidationError, match="waiting requires"):
        StageResult.model_validate(data)


def test_unknown_hard_check_rejected(engine, run_id):
    engine.advance(run_id)
    data = task_for(engine, run_id, "WF00")["result"]
    data["checks"][0]["status"] = "unknown"
    with pytest.raises(ValidationError, match="hard checks"):
        StageResult.model_validate(data)


def test_all_protocol_payload_fields_covered():
    root = Path(__file__).parents[1]
    for spec in STAGES.values():
        body = (root / spec.protocol).read_text(encoding="utf-8")
        table = body.split("## payload 交付格式")[1].split("\n## ")[0]
        names = set()
        for row in table.splitlines():
            if row.startswith("| ") and not row.startswith(("| 字段", "| ---")):
                names.update(x.strip() for x in row.split("|")[1].split("/"))
        assert names == set(PAYLOAD_MODELS[spec.artifact_type].model_fields), spec.stage_id


def test_http_auth_dedup_and_progress(tmp_path):
    with TestClient(create_app(tmp_path, "test-token")) as client:
        assert client.get("/healthz").json()["external_side_effects"] is False
        assert client.get("/stages").status_code == 401
        headers = {"Authorization": "Bearer test-token"}
        assert len(client.get("/stages", headers=headers).json()) == 12
        body = {"schedule_key": "api-event"}
        run = client.post("/runs", json=body, headers=headers).json()
        assert client.post("/runs", json=body, headers=headers).json()["run_id"] == run["run_id"]
        for _ in range(3):
            run = client.post(f"/runs/{run['run_id']}/advance", headers=headers).json()
        assert run["status"] == "blocked"
        assert client.get("/runs/missing", headers=headers).status_code == 404
        assert (
            client.post(
                "/runs", json={"schedule_key": "new", "publish": True}, headers=headers
            ).status_code
            == 422
        )
        assert (
            client.post(
                f"/stages/WF08/tasks/{run['tasks'][0]['task_id']}/execute", headers=headers
            ).status_code
            == 409
        )
        assert client.post(f"/runs/{run['run_id']}/stop", headers=headers).json()["stopped"]


def test_empty_token_fails_closed(tmp_path):
    with TestClient(create_app(tmp_path, "")) as client:
        assert client.get("/stages", headers={"Authorization": "Bearer "}).status_code == 401
