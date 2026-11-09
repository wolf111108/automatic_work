import pytest

from automatic_work.engine import Engine, RunInput


@pytest.fixture
def engine(tmp_path):
    return Engine(tmp_path / "runtime")


@pytest.fixture
def run_id(engine):
    return engine.create_run(RunInput(schedule_key="fixture-run"))


def task_for(engine, run_id, stage):
    return next(t for t in engine.ledger.snapshot(run_id)["tasks"] if t["stage_id"] == stage)
