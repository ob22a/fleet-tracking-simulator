"""Command line entry point: ``velocity-sim <command>``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from .paths import CONFIG_DIR, DEFAULT_CONFIG, REPO_ROOT


def _cmd_config_schema(args: argparse.Namespace) -> int:
    from .config.schema import write_schema

    p = write_schema(args.out)
    print(f"wrote {p}")
    return 0


def _cmd_config_docs(args: argparse.Namespace) -> int:
    from .config.schema import markdown_reference

    Path(args.out).write_text(markdown_reference())
    print(f"wrote {args.out}")
    return 0


def _cmd_config_check(args: argparse.Namespace) -> int:
    from .config import ConfigManager
    from .store import mask_url

    cfg = ConfigManager(args.config).config
    print(f"config OK (profile={cfg.profile}, seed={cfg.simulation.seed}, store={mask_url(cfg.store.url)})")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    """Headless fast-forward run: prints one JSON line per reported tick."""
    import json
    from datetime import UTC, datetime

    from .config import ConfigManager
    from .engine import Engine, NetworkRT

    mgr = ConfigManager(args.config)
    if args.seed is not None:
        mgr.patch({"simulation": {"seed": args.seed}})
    if args.profile:
        mgr.patch({"profile": args.profile})
    net = NetworkRT.from_dict(json.loads(Path(args.network).read_text()))
    start = datetime.fromisoformat(args.start.replace("Z", "+00:00")) if args.start else datetime(2026, 1, 1, tzinfo=UTC)
    eng = Engine(net, mgr.config, start_time=start)
    out = sys.stdout
    for _ in range(args.ticks):
        eng.step()
        if eng.tick % args.every == 0:
            msg = eng.tick_message()
            if args.events:
                msg["events"] = eng.drain_events()
            out.write(json.dumps(msg, separators=(",", ":")) + "\n")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api import create_app
    from .config import ConfigManager

    cfg = ConfigManager(args.config).config
    app = create_app(args.config, store_url=args.store)
    host = args.host or cfg.server.host
    port = args.port or cfg.server.port
    print(f"Velocity Bus simulator on http://{host}:{port}  (config: {args.config})")
    uvicorn.run(app, host=host, port=port, log_level=args.log_level)
    return 0


def _cmd_openapi(args: argparse.Namespace) -> int:
    import json

    from .api import create_app

    app = create_app(None, store_url="sqlite:///:memory:", run_loop=False, ui_dist=None)
    Path(args.out).write_text(json.dumps(app.openapi(), indent=2) + "\n")
    print(f"wrote {args.out}")
    return 0


def _cmd_demo_seed(args: argparse.Namespace) -> int:
    """Load the illustrative Addis Ababa demo network into the configured store (opt-in)."""
    import json

    from .config import ConfigManager
    from .paths import PACKAGE_DIR
    from .store import NetworkStore

    cfg = ConfigManager(args.config).config
    base = Path(args.config).resolve().parent.parent
    store = NetworkStore(args.store or cfg.store.url, base_dir=base)
    pkg = json.loads((PACKAGE_DIR / "data" / "demo-network.json").read_text())
    counts = store.import_package(pkg, author=args.author or cfg.curation.author, mode=args.mode)
    print(f"demo network loaded into {store.url}: {counts}")
    return 0


def _open_store(args: argparse.Namespace) -> tuple[Any, Any]:
    from .config import ConfigManager
    from .store import NetworkStore

    cfg = ConfigManager(args.config).config
    base = Path(args.config).resolve().parent.parent
    return cfg, NetworkStore(args.store or cfg.store.url, base_dir=base, snap_max_m=cfg.curation.stop_snap_max_meters,
                             dedup_threshold_m=cfg.curation.dedup_mean_distance_meters)


def _cmd_import_network(args: argparse.Namespace) -> int:
    """Load a network file (stops, routes, optional congestion and buses) straight into the database."""
    import json

    from .errors import ProblemError
    from .store import mask_url

    try:
        pkg = json.loads(Path(args.file).read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"error: {args.file} does not exist", file=sys.stderr)
        return 2
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"error: {args.file} is not valid JSON: {exc}", file=sys.stderr)
        return 2
    cfg, store = _open_store(args)
    try:
        result = store.import_package(pkg, author=args.author or cfg.curation.author, mode=args.mode, dry_run=args.dry_run)
    except ProblemError as exc:
        print(f"error: {exc.detail}", file=sys.stderr)
        for v in exc.violations or []:
            if v.get("severity") == "error":
                print(f"  - {v['message']}", file=sys.stderr)
        return 1
    if not result["ok"]:
        print(f"error: the file has {len(result['errors'])} problem(s); nothing would be imported", file=sys.stderr)
        for e in result["errors"]:
            print(f"  - {e}", file=sys.stderr)
        return 1
    c = result["imported"]
    verb = "would import" if args.dry_run else f"imported into {mask_url(store.url)} ({args.mode})"
    print(f"{verb}: {c['stops']} stops, {c['routes']} routes, {c['segments']} congestion segments, {c['buses']} buses")
    for w in result["warnings"]:
        print(f"  warning: {w}")
    if not args.dry_run:
        print("A running simulator on this database picks the change up within a second or two.")
    return 0


def _cmd_export_network(args: argparse.Namespace) -> int:
    """Write the current network to a file that import-network (or the UI's Import) can load again."""
    import json

    cfg, store = _open_store(args)
    pkg = store.export_package(fixture_set=cfg.curation.fixture_set, instance=cfg.ingest.simulator_instance,
                               author=args.author or cfg.curation.author, include_conditions=not args.spring_only)
    text = json.dumps(pkg, indent=2, ensure_ascii=False) + "\n"
    if args.out == "-":
        sys.stdout.write(text)
    else:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}: {len(pkg['stops'])} stops, {len(pkg['routes']) // 2} routes, {len(pkg['buses'])} buses")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="velocity-sim", description="Velocity Bus simulator")
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="path to simulator.config.yaml")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("config-schema", help="write the config JSON Schema")
    s.add_argument("--out", default=str(CONFIG_DIR / "simulator.config.schema.json"))
    s.set_defaults(func=_cmd_config_schema)

    s = sub.add_parser("config-docs", help="write docs/config-reference.md")
    s.add_argument("--out", default=str(REPO_ROOT / "docs" / "config-reference.md"))
    s.set_defaults(func=_cmd_config_docs)

    s = sub.add_parser("run", help="headless run of a network JSON file, JSON lines on stdout")
    s.add_argument("--network", required=True, help="network JSON (same shape as tests/fixtures/addis-demo.json)")
    s.add_argument("--ticks", type=int, default=100)
    s.add_argument("--every", type=int, default=1, help="print every N ticks")
    s.add_argument("--seed", type=int)
    s.add_argument("--profile")
    s.add_argument("--start", help="RFC 3339 start of the simulated clock")
    s.add_argument("--events", action="store_true", help="include events in each line")
    s.set_defaults(func=_cmd_run)

    s = sub.add_parser("serve", help="run the simulator API, live stream and web UI")
    s.add_argument("--host")
    s.add_argument("--port", type=int)
    s.add_argument("--store", help="override store.url")
    s.add_argument("--log-level", default="info")
    s.set_defaults(func=_cmd_serve)

    s = sub.add_parser("openapi", help="write contracts/simulator-api.openapi.json")
    s.add_argument("--out", default=str(REPO_ROOT / "contracts" / "simulator-api.openapi.json"))
    s.set_defaults(func=_cmd_openapi)

    s = sub.add_parser("demo-seed", help="load the illustrative Addis Ababa demo network (opt-in)")
    s.add_argument("--store", help="override store.url")
    s.add_argument("--author")
    s.add_argument("--mode", choices=["merge", "replace"], default="merge")
    s.set_defaults(func=_cmd_demo_seed)

    s = sub.add_parser("import-network", help="load a network file (stops, routes, buses) into the database")
    s.add_argument("file", help="JSON file in the export format, e.g. samples/addis-test-network.json")
    s.add_argument("--mode", choices=["merge", "replace"], default="merge",
                   help="merge = add and update by code (default); replace = delete the current network first")
    s.add_argument("--dry-run", action="store_true", help="only check the file")
    s.add_argument("--store", help="override store.url")
    s.add_argument("--author", help="name recorded in the change history")
    s.set_defaults(func=_cmd_import_network)

    s = sub.add_parser("export-network", help="write the network to a file that import-network can load")
    s.add_argument("--out", default="network-export.json", help="file to write, or - for stdout")
    s.add_argument("--spring-only", action="store_true",
                   help="leave out congestion segments, colours and bus knobs (the exact package Spring receives)")
    s.add_argument("--store", help="override store.url")
    s.add_argument("--author")
    s.set_defaults(func=_cmd_export_network)

    s = sub.add_parser("config-check", help="validate the config file")
    s.set_defaults(func=_cmd_config_check)
    return p


def main(argv: list[str] | None = None) -> int:
    from pydantic import ValidationError

    from .config import ConfigError, describe_config_error

    parser = build_parser()
    args = parser.parse_args(argv)
    if not Path(args.config).is_file():
        print(f"config INVALID: {args.config} does not exist (pass --config <file>)", file=sys.stderr)
        return 2
    try:
        return int(args.func(args) or 0)
    except (ConfigError, ValidationError) as exc:
        if isinstance(exc, ValidationError) and exc.title != "SimConfig":
            raise
        print(f"config INVALID in {args.config}:\n  {describe_config_error(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
