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
    parser = argparse.ArgumentParser(description="automatic_work draft pipeline")
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("AW_DATA_DIR", "var")))
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser(
        "demo", help="Run WF00/WF01 fixtures; verify WF02 blocks without a provider"
    )
    demo.add_argument("--key", default=None)
    demo.add_argument("--objective", default="验证离线工作流骨架")
    draft = sub.add_parser(
        "draft", help="Run the real text draft chain WF00-WF03 (topic + sources)"
    )
    draft.add_argument("--key", required=True)
    draft.add_argument("--topic", required=True)
    draft.add_argument("--source", action="append", default=[], help="RSS or page URL (repeatable)")
    draft.add_argument("--objective", default=None)
    draft.add_argument("--content-budget", type=int, default=None, help="CNY minor units")
    draft.add_argument("--daily-budget", type=int, default=None, help="CNY minor units")
    draft.add_argument("--deadline-minutes", type=int, default=30)
    for action in ("status", "advance", "stop", "archive"):
        cmd = sub.add_parser(action)
        cmd.add_argument("run_id")
    export = sub.add_parser(
        "export-script", help="Export current ScriptPackage and Markdown without overwrite"
    )
    export.add_argument("run_id")
    export.add_argument("--output", type=Path, required=True)
    sub.add_parser("init")
    sub.add_parser("recovery")
    sub.add_parser("reconcile", help="List unknown costs, effects and expired leases")
    calls = sub.add_parser("provider-calls", help="List recorded billable model calls")
    calls.add_argument("--run-id", default=None)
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
    from .config import from_env

    readonly = args.command in (
        "status",
        "reconcile",
        "provider-calls",
        "recovery",
        "export-script",
        "stop",
        "init",
        "demo",
    )
    from .config import RuntimeConfig

    config = RuntimeConfig() if readonly else from_env()
    if args.command == "draft":
        if not config.is_draft:
            parser.error("Set AW_ENVIRONMENT=draft and the three stage modes before drafting")
        # CLI flags are an explicit local operator approval; API bodies cannot raise ceilings.
        from dataclasses import replace

        overrides = {}
        if args.content_budget is not None:
            overrides["content_budget_minor"] = args.content_budget
        if args.daily_budget is not None:
            overrides["daily_budget_minor"] = args.daily_budget
        config = replace(config, **overrides).validate()
    engine = Engine(args.data_dir, config=None if args.command == "demo" else config)
    try:
        if args.command == "demo":
            result = engine.demo(
                RunInput(schedule_key=args.key or str(uuid4()), objective=args.objective)
            )
        elif args.command == "draft":
            spec = RunInput(
                schedule_key=args.key,
                objective=args.objective or f"为主题「{args.topic}」制作短视频草稿",
                deadline_minutes=args.deadline_minutes,
                topic=args.topic,
                sources=args.source,
                content_budget_minor=args.content_budget,
                daily_budget_minor=args.daily_budget,
            )
            result = engine.draft(spec)
        elif args.command == "export-script":
            result = engine.export_script(args.run_id, args.output)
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
        elif args.command == "reconcile":
            result = engine.ledger.reconcile_report()
        elif args.command == "provider-calls":
            result = engine.ledger.provider_calls(args.run_id)
        else:
            result = {"tasks": engine.ledger.expired_leases(), "next_action": "reconcile"}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except WorkflowError as exc:
        print(json.dumps({"error": {"code": exc.code, "message": str(exc)}}, ensure_ascii=False))
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
