import json
import socket
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from conftest import task_for
from pydantic import ValidationError

from automatic_work.adapters import OfflinePlanner
from automatic_work.contracts import ArtifactEnvelope, ArtifactRef, TaskRequest, utcnow
from automatic_work.engine import Engine, RunInput
from automatic_work.errors import WorkflowError
from automatic_work.stages import descendants


def test_demo_is_offline_and_fails_closed(engine, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("Offline demo tried to access the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    result = engine.demo(RunInput(schedule_key="demo"))
    states = {t["stage_id"]: t["state"] for t in result["tasks"]}
    assert states["WF00"] == states["WF01"] == "succeeded"
    assert states["WF02"] == result["status"] == "blocked"
    assert all(states[f"WF{i:02d}"] == "planned" for i in range(3, 12))
    outputs = [t["result"] for t in result["tasks"] if t["result"]]
    assert all(r["side_effects"] == [] and r["cost"]["amount_minor"] == 0 for r in outputs)
    for r in outputs:
        for ref in r["output_refs"]:
            envelope = engine.store.load(ArtifactRef.model_validate(ref))
            assert envelope.run_id == result["run_id"]


def test_schedule_dedup_and_conflict(engine, run_id):
    assert engine.create_run(RunInput(schedule_key="fixture-run")) == run_id
    with pytest.raises(WorkflowError, match="another intent"):
        engine.create_run(RunInput(schedule_key="fixture-run", objective="different"))
    assert len(engine.ledger.snapshot(run_id)["tasks"]) == 12


def test_restart_recovers_checkpoint_and_idempotent_execution(engine, run_id):
    task = task_for(engine, run_id, "WF00")
    first = engine.execute(task["task_id"])
    restored = Engine(engine.ledger.path.parent.parent)
    second = restored.execute(task["task_id"])
    assert first == second
    events = restored.ledger.pending_events()
    assert len([e for e in events if e["event_type"] == "task.succeeded"]) == 1
    assert task_for(restored, run_id, "WF01")["state"] == "ready"


def test_dependency_prevents_skipping_to_publishing(engine, run_id):
    with pytest.raises(WorkflowError, match="not ready"):
        engine.execute(task_for(engine, run_id, "WF08")["task_id"])


def test_stop_prevents_new_work_and_keeps_completed_evidence(engine, run_id):
    engine.advance(run_id)
    engine.ledger.stop(run_id)
    assert engine.advance(run_id)["status"] == "cancelled"
    assert task_for(engine, run_id, "WF00")["state"] == "succeeded"
    with pytest.raises(WorkflowError, match="stopped"):
        engine.execute(task_for(engine, run_id, "WF01")["task_id"])


def test_deadline_no_execution(engine, run_id):
    task = task_for(engine, run_id, "WF00")
    req = TaskRequest.model_validate(task["request"])
    req.deadline_at = utcnow() - timedelta(seconds=1)
    with engine.ledger.transaction() as db:
        db.execute(
            "UPDATE tasks SET request=? WHERE task_id=?", (req.model_dump_json(), req.task_id)
        )
    with pytest.raises(WorkflowError, match="deadline"):
        engine.execute(req.task_id)
    assert task_for(engine, run_id, "WF00")["result"] is None


def test_lease_exclusive_and_expiry_requires_reconciliation(engine, run_id):
    tid = task_for(engine, run_id, "WF00")["task_id"]
    _, token = engine.ledger.claim(tid, lease_seconds=-1)
    assert engine.ledger.expired_leases()[0]["task_id"] == tid
    with pytest.raises(WorkflowError, match="not ready"):
        engine.ledger.claim(tid)
    with pytest.raises(WorkflowError, match="no longer valid"):
        engine.ledger.heartbeat(tid, token)


def test_heartbeat_rejects_other_worker(engine, run_id):
    tid = task_for(engine, run_id, "WF00")["task_id"]
    _, token = engine.ledger.claim(tid)
    with pytest.raises(WorkflowError):
        engine.ledger.heartbeat(tid, "other-worker")
    engine.ledger.heartbeat(tid, token)


def test_corruption_blocks_downstream_and_cached_result(engine, run_id):
    engine.advance(run_id)
    result = task_for(engine, run_id, "WF00")["result"]
    ref = ArtifactRef.model_validate(result["output_refs"][0])
    (engine.store.root / ref.sha256).write_bytes(b"corrupt")
    result = engine.execute(task_for(engine, run_id, "WF01")["task_id"])
    assert result.result_status == "blocked" and result.error.code == "E_HASH_MISMATCH"
    with pytest.raises(WorkflowError, match="integrity"):
        engine.execute(task_for(engine, run_id, "WF00")["task_id"])


def test_unregistered_reference_cannot_enter_stage(engine, run_id):
    engine.advance(run_id)
    task = task_for(engine, run_id, "WF01")
    req = TaskRequest.model_validate(task["request"])
    req.input_refs[0].artifact_id = "unknown"
    with engine.ledger.transaction() as db:
        db.execute(
            "UPDATE tasks SET request=? WHERE task_id=?", (req.model_dump_json(), req.task_id)
        )
    result = engine.execute(req.task_id)
    assert result.error.code == "E_INPUT_INVALIDATED"


def test_artifact_identity_must_match_ref(engine, run_id):
    engine.advance(run_id)
    ref = ArtifactRef.model_validate(task_for(engine, run_id, "WF00")["result"]["output_refs"][0])
    ref.artifact_id = "different"
    with pytest.raises(WorkflowError, match="does not match"):
        engine.store.load(ref)


@pytest.mark.parametrize(
    "uri", ["file:///etc/passwd", "https://example.com/file", "object://sha256/../../x"]
)
def test_storage_rejects_arbitrary_locations(engine, uri):
    with pytest.raises(WorkflowError, match="content-addressed"):
        engine.store.read(uri, "0" * 64)


def test_storage_detects_symlink(engine, tmp_path):
    target = tmp_path / "elsewhere"
    target.write_bytes(b"sample")
    (engine.store.root / ("0" * 64)).symlink_to(target)
    with pytest.raises(WorkflowError, match="Symlinked"):
        engine.store.read("object://sha256/" + "0" * 64, "0" * 64)


def test_completion_failure_does_not_register_or_emit_success(engine, run_id, monkeypatch):
    original = engine.ledger.event

    def fault(db, event_type, *args, **kwargs):
        if event_type == "task.succeeded":
            raise sqlite3.OperationalError("injected transaction failure")
        return original(db, event_type, *args, **kwargs)

    monkeypatch.setattr(engine.ledger, "event", fault)
    with pytest.raises(sqlite3.OperationalError):
        engine.advance(run_id)
    with engine.ledger.connect() as db:
        assert db.execute("SELECT count(*) FROM artifacts").fetchone()[0] == 0
    assert not any(e["event_type"] == "task.succeeded" for e in engine.ledger.pending_events())
    assert task_for(engine, run_id, "WF00")["state"] == "running"


def test_outbox_persists_until_ack(engine, run_id):
    event = engine.ledger.pending_events()[0]
    restored = Engine(engine.ledger.path.parent.parent)
    assert restored.ledger.pending_events()[0] == event
    restored.ledger.acknowledge(event["event_id"])
    restored.ledger.acknowledge(event["event_id"])
    assert restored.ledger.pending_events() == []


def test_invalidation_preserves_bytes_and_marks_dependents(engine, run_id):
    engine.advance(run_id)
    ref = ArtifactRef.model_validate(task_for(engine, run_id, "WF00")["result"]["output_refs"][0])
    original = engine.store.read(ref.uri, ref.sha256)
    affected = engine.ledger.invalidate(run_id, "WF00", "Strategy was revoked")
    assert "WF08" in affected and "WF11" not in affected
    assert not engine.ledger.is_current(ref)
    assert engine.store.read(ref.uri, ref.sha256) == original
    assert task_for(engine, run_id, "WF08")["state"] == "needs_revision"


def test_visual_rework_keeps_audio_independent():
    assert descendants("WF04") == {"WF06", "WF07", "WF08", "WF09", "WF10"}


def test_archive_is_explicit_and_does_not_recurse(engine, run_id):
    engine.advance(run_id)
    tid = engine.request_archive(run_id)
    assert engine.request_archive(run_id) == tid
    result = engine.execute(tid)
    assert result.result_status == "blocked" and result.stage_id == "WF11"
    assert engine.request_archive(run_id) == tid
    assert len(engine.ledger.snapshot(run_id)["tasks"]) == 12


def test_unexpected_adapter_error_is_sanitized(engine, run_id):
    class Broken:
        def execute(self, *args):
            raise RuntimeError("secret-token-should-not-escape")

    engine.adapters["WF00"] = Broken()
    result = engine.execute(task_for(engine, run_id, "WF00")["task_id"])
    assert result.error.code == "E_ADAPTER_FAILURE"
    assert "secret-token" not in result.model_dump_json()


def test_invalid_output_cannot_be_registered(engine, run_id):
    class Invalid(OfflinePlanner):
        def execute(self, *args):
            out = super().execute(*args)
            del out.payload["deadline_at"]
            return out

    engine.adapters["WF00"] = Invalid()
    result = engine.execute(task_for(engine, run_id, "WF00")["task_id"])
    assert result.error.code == "E_CONTRACT" and not result.output_refs


def test_input_invalidated_mid_execution_cannot_commit(engine, run_id):
    from automatic_work.adapters import OfflineResearch

    class Revoke(OfflineResearch):
        def execute(self, *args):
            out = super().execute(*args)
            engine.ledger.invalidate(run_id, "WF00", "revoked while worker active")
            return out

    engine.advance(run_id)
    engine.adapters["WF01"] = Revoke()
    with pytest.raises(WorkflowError, match="Stale worker"):
        engine.execute(task_for(engine, run_id, "WF01")["task_id"])
    assert task_for(engine, run_id, "WF01")["state"] == "needs_revision"


def test_budget_concurrent_reservations_do_not_overspend(engine):
    engine.ledger.configure_budget("content", 100)
    engine.ledger.configure_budget("day", 100)

    def reserve(key):
        try:
            engine.ledger.reserve(key, "content", "day", 80)
            return True
        except WorkflowError:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(reserve, ["a", "b"])) == 1


def test_unknown_cost_keeps_reservation(engine):
    engine.ledger.configure_budget("content", 100)
    engine.ledger.configure_budget("day", 100)
    engine.ledger.reserve("a", "content", "day", 100)
    engine.ledger.settle("a", None)
    with pytest.raises(WorkflowError, match="insufficient"):
        engine.ledger.reserve("b", "content", "day", 1)
    engine.ledger.settle("a", 40)
    engine.ledger.reserve("b", "content", "day", 60)


def test_budget_idempotence_and_no_implicit_authorization(engine):
    with pytest.raises(WorkflowError, match="Missing"):
        engine.ledger.reserve("a", "c", "d", 0)
    engine.ledger.configure_budget("c", 10)
    engine.ledger.configure_budget("d", 10)
    engine.ledger.reserve("a", "c", "d", 10)
    engine.ledger.reserve("a", "c", "d", 10)
    with pytest.raises(WorkflowError, match="reused"):
        engine.ledger.reserve("a", "c", "d", 9)
    with pytest.raises(WorkflowError, match="exceeds"):
        engine.ledger.settle("a", 11)
    engine.ledger.settle("a", 8)
    engine.ledger.settle("a", 8)
    with pytest.raises(WorkflowError, match="rewritten"):
        engine.ledger.settle("a", 0)


def test_envelope_schema_and_stage_binding(engine, run_id):
    engine.advance(run_id)
    ref = task_for(engine, run_id, "WF00")["result"]["output_refs"][0]
    data = json.loads(engine.store.read(ref["uri"], ref["sha256"]))
    data["schema_version"] = "2.0.0"
    with pytest.raises(ValidationError):
        ArtifactEnvelope.model_validate(data)
    data["schema_version"] = "1.0.0"
    data["stage_id"] = "WF01"
    with pytest.raises(ValidationError, match="does not belong"):
        ArtifactEnvelope.model_validate(data)
