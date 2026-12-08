"""Command line entry point: ``velocity-sim <command>``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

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

    try:
        cfg = ConfigManager(args.config).config
    except Exception as exc:  # noqa: BLE001 - report any validation error to the user
        print(f"config INVALID: {exc}", file=sys.stderr)
        return 1
    print(f"config OK (profile={cfg.profile}, seed={cfg.simulation.seed}, store={cfg.store.url})")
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

    s = sub.add_parser("config-check", help="validate the config file")
    s.set_defaults(func=_cmd_config_check)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
