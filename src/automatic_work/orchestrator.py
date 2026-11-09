"""Scheduler-neutral entrypoint. Stage implementations must explicitly register."""
from __future__ import annotations
from typing import Protocol, Any
from .contracts import STAGES, ContractError
from .ledger import Ledger

class StageHandler(Protocol):
    def execute(self, request: dict[str, Any]) -> dict[str, Any]: ...

class Orchestrator:
    def __init__(self, ledger: Ledger):
        self.ledger = ledger

    def describe(self) -> list[dict[str, Any]]:
        return [{"stage_id": key, "name": item[0], "artifact_type": item[1],
                 "upstream": list(item[2]), "implementation": "not_implemented"}
                for key, item in STAGES.items()]

    def execute(self, run_id: str, stage: str) -> dict[str, Any]:
        if stage not in STAGES:
            raise ContractError("unknown stage")
        # Future implementations must add input/reference and policy validation,
        # leases, budgets and transactional artifact/outbox commit before dispatch.
        return self.ledger.block_unimplemented(run_id, stage)
