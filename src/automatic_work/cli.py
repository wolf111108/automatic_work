import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from .contracts import ArtifactEnvelope, StageResult, TaskRequest
from .engine import Engine, RunInput
from .errors import WorkflowError
from .payloads import PAYLOAD_MODELS


def main():
    parser = argparse.ArgumentParser(description="automatic_work offline skeleton")
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("AW_DATA_DIR", "var")))
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser(
        "demo", help="Run WF00/WF01 fixtures; verify WF02 blocks without a provider"
    )
    demo.add_argument("--key", default=None)
    demo.add_argument("--objective", default="验证离线工作流骨架")
    for action in ("status", "advance", "stop", "archive"):
        cmd = sub.add_parser(action)
        cmd.add_argument("run_id")
    sub.add_parser("init")
    sub.add_parser("recovery")
    schemas = sub.add_parser("schemas")
    schemas.add_argument("--output", type=Path, default=Path("schemas"))
    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        from .api import create_app

        if not os.environ.get("AW_API_TOKEN"):
            parser.error("Set AW_API_TOKEN before starting the server")
        uvicorn.run(create_app(args.data_dir), host="127.0.0.1", port=args.port, workers=1)
        return
    if args.command == "schemas":
        args.output.mkdir(parents=True, exist_ok=True)
        for model in (ArtifactEnvelope, TaskRequest, StageResult, *PAYLOAD_MODELS.values()):
            (args.output / f"{model.__name__}.schema.json").write_text(
                json.dumps(model.model_json_schema(), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        print(f"Exported {3 + len(PAYLOAD_MODELS)} schemas to {args.output}")
        return
    engine = Engine(args.data_dir)
    try:
        if args.command == "demo":
            result = engine.demo(
                RunInput(schedule_key=args.key or str(uuid4()), objective=args.objective)
            )
        elif args.command == "init":
            result = {"status": "initialized", "data_dir": str(args.data_dir.resolve())}
        elif args.command == "status":
            result = engine.ledger.snapshot(args.run_id)
        elif args.command == "advance":
            result = engine.advance(args.run_id)
        elif args.command == "stop":
            engine.ledger.stop(args.run_id)
            result = engine.ledger.snapshot(args.run_id)
        elif args.command == "archive":
            result = engine.execute(engine.request_archive(args.run_id)).model_dump(mode="json")
        else:
            result = {"tasks": engine.ledger.expired_leases(), "next_action": "reconcile"}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except WorkflowError as exc:
        print(json.dumps({"error": {"code": exc.code, "message": str(exc)}}, ensure_ascii=False))
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
