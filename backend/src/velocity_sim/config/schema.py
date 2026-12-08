"""Export the JSON Schema and a Markdown reference for the config file."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import BusKnobs, SimConfig

_KNOB_DOCS = {f.alias or n: f.description or "" for n, f in BusKnobs.model_fields.items()}


def json_schema() -> dict[str, Any]:
    schema = SimConfig.model_json_schema(by_alias=True)
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "Velocity Bus simulator configuration"
    return schema


def write_schema(path: str | Path) -> Path:
    p = Path(path)
    p.write_text(json.dumps(json_schema(), indent=2) + "\n")
    return p


def markdown_reference() -> str:
    schema = json_schema()
    defs = schema.get("$defs", {})
    defaults = SimConfig().model_dump(by_alias=True)
    lines = [
        "# Configuration reference",
        "",
        "Generated from the config model (`velocity-sim config-docs`). Do not edit by hand.",
        "",
        "| Key | Type | Default | Description |",
        "|---|---|---|---|",
    ]

    def resolve(node: dict[str, Any]) -> dict[str, Any]:
        if "$ref" in node:
            return defs[node["$ref"].split("/")[-1]]
        for alt in node.get("anyOf", []):
            if "$ref" in alt:
                return defs[alt["$ref"].split("/")[-1]]
        return node

    def typ(node: dict[str, Any]) -> str:
        if "enum" in node:
            return " \\| ".join(map(str, node["enum"]))
        if "anyOf" in node:
            return " \\| ".join(typ(a) for a in node["anyOf"] if a.get("type") != "null") or "any"
        if "$ref" in node:
            return "object"
        return str(node.get("type", "object"))

    def walk(props: dict[str, Any], prefix: str, dflt: Any) -> None:
        for name, node in props.items():
            key = f"{prefix}{name}"
            target = resolve(node)
            d = dflt.get(name) if isinstance(dflt, dict) else None
            if target.get("properties") and not isinstance(d, list):
                if name in _KNOB_DOCS and prefix == "defaults.":
                    lines.append(f"| `{key}` | object | | {_KNOB_DOCS[name]} |")
                walk(target["properties"], key + ".", d or {})
                continue
            desc = node.get("description") or target.get("description") or _KNOB_DOCS.get(name, "")
            desc = desc.replace("|", "\\|")
            dv = json.dumps(d) if d is not None else "—"
            lines.append(f"| `{key}` | {typ(node)} | `{dv}` | {desc} |")

    walk(schema["properties"], "", defaults)
    lines += ["", "List entries:", ""]
    for name in ("RouteOverride", "BusOverride"):
        props = defs[name]["properties"]
        lines.append(f"- **{name}**: " + ", ".join(f"`{k}`" for k in props))
    return "\n".join(lines) + "\n"
