import copy
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from automatic_work.contracts import ContractError, STAGES, artifact_ref
from automatic_work.ledger import Ledger
from automatic_work.orchestrator import Orchestrator
from automatic_work.storage import ArtifactStore, IntegrityError

FIXTURE = Path(__file__).resolve().parents[1] / "examples/offline-run.json"

class SkeletonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ledger = Ledger(self.root)
        self.spec = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def tearDown(self):
        self.temp.cleanup()

    def test_create_run_is_idempotent_and_persistent(self):
        run, created = self.ledger.create_run(self.spec, "request-1")
        self.assertTrue(created)
        self.assertEqual((run, False), Ledger(self.root).create_run(self.spec, "request-1"))
        state = Ledger(self.root).inspect_run(run)
        self.assertEqual(len(state["tasks"]), 12)
        self.assertEqual({t["stage_id"] for t in state["tasks"]}, set(STAGES))
        self.assertTrue(all(t["status"] == "planned" for t in state["tasks"]))
        changed = copy.deepcopy(self.spec)
        changed["objective"] = "different"
        with self.assertRaises(ContractError):
            self.ledger.create_run(changed, "request-1")

    def test_concurrent_delivery_creates_only_one_run(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.ledger.create_run(self.spec, "duplicate"), range(4)))
        self.assertEqual(len({r[0] for r in results}), 1)
        self.assertEqual(sum(created for _, created in results), 1)

    def test_reject_unapproved_modes_budget_missing_snapshot_and_expired(self):
        for mutate in (
            lambda x: x.update(mode="authorized_api"),
            lambda x: x.update(max_cost={"currency": "CNY", "amount_minor": 1}),
            lambda x: x.pop("strategy_ref"),
            lambda x: x.update(deadline_at="2000-01-01T00:00:00Z"),
            lambda x: x.update(deadline_at="2099-01-01T00:00:00"),
        ):
            invalid = copy.deepcopy(self.spec)
            mutate(invalid)
            with self.assertRaises(ContractError):
                self.ledger.create_run(invalid, "bad")
        with self.ledger.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)

    def test_unimplemented_stage_is_blocked_and_never_success(self):
        run, _ = self.ledger.create_run(self.spec, "blocked")
        orch = Orchestrator(self.ledger)
        result = orch.execute(run, "WF08")
        self.assertEqual(result["result_status"], "blocked")
        self.assertEqual(result["side_effects"], [])
        self.assertEqual(result["output_refs"], [])
        self.assertEqual(result, orch.execute(run, "WF08"))
        self.assertEqual(self.ledger.inspect_run(run)["status"], "blocked")
        with self.ledger.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)
        with self.assertRaises(ContractError):
            orch.execute(run, "WF99")

    def test_object_is_content_addressed_and_detects_tampering(self):
        store = ArtifactStore(self.root)
        uri, sha = store.put_json({"message": "测试", "n": 1})
        self.assertEqual(uri, "object:sha256:" + sha)
        self.assertEqual((uri, sha), store.put_json({"n": 1, "message": "测试"}))
        self.assertEqual(store.read_json(sha)["n"], 1)
        (self.root / "objects" / sha).write_text("{}")
        with self.assertRaises(IntegrityError):
            store.read_json(sha)
        with self.assertRaises(IntegrityError):
            store.put_json({"message": "测试", "n": 1})
        with self.assertRaises(IntegrityError):
            store.read_json("../escape")

    def test_artifact_ref_rejects_invalid_digest_revision_and_major(self):
        valid = {"artifact_id": "a", "artifact_type": "RunBrief", "revision": 1,
                 "schema_version": "1.0.0", "uri": "object:sha256:" + "a"*64, "sha256": "a"*64}
        self.assertEqual(artifact_ref(valid), valid)
        for key, value in (("sha256", "bad"), ("revision", True), ("schema_version", "2.0.0")):
            bad = dict(valid, **{key: value})
            with self.assertRaises(ContractError):
                artifact_ref(bad)

if __name__ == "__main__":
    unittest.main()
