"""Command-line adapter; no network or platform access."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from .contracts import ContractError
from .ledger import Ledger
from .orchestrator import Orchestrator

def main() -> int:
    p = argparse.ArgumentParser(prog="automatic-work")
    p.add_argument("--data-dir", type=Path, default=Path(".runtime"), help="private runtime directory (outside source control)")
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("stages", help="show workflow stage registry")
    create = commands.add_parser("create-run", help="create an offline run from JSON")
    create.add_argument("spec", type=Path)
    create.add_argument("--key", required=True, help="idempotency key for this business request")
    inspect = commands.add_parser("inspect", help="inspect a run")
    inspect.add_argument("run_id")
    execute = commands.add_parser("execute", help="invoke a stage (currently returns blocked)")
    execute.add_argument("run_id")
    execute.add_argument("stage")
    args = p.parse_args()
    try:
        ledger = Ledger(args.data_dir)
        service = Orchestrator(ledger)
        if args.command == "stages":
            result = service.describe()
        elif args.command == "create-run":
            with args.spec.open(encoding="utf-8") as f:
                spec = json.load(f)
            run_id, created = ledger.create_run(spec, args.key)
            result = {"run_id": run_id, "created": created, "mode": "dry_run"}
        elif args.command == "inspect":
            result = ledger.inspect_run(args.run_id)
        else:
            result = service.execute(args.run_id, args.stage)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ContractError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
