"""Load, merge and save the YAML configuration.

Precedence (lowest -> highest):
built-in defaults < main file < profile overlay < VSIM__* environment < runtime overrides (UI).
"""

from __future__ import annotations

import copy
import io
import os
import re
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from .models import SimConfig

_ENV_REF = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")
ENV_PREFIX = "VSIM__"


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_REF.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def _plain(node: Any) -> Any:
    """Convert ruamel CommentedMap/Seq into plain Python containers."""
    if isinstance(node, dict):
        return {str(k): _plain(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_plain(v) for v in node]
    return node


def env_overrides(environ: dict[str, str] | None = None) -> dict[str, Any]:
    """``VSIM__SIMULATION__SEED=7`` -> ``{"simulation": {"seed": 7}}`` (values parsed as YAML scalars)."""
    environ = os.environ if environ is None else environ
    out: dict[str, Any] = {}
    y = YAML(typ="safe")
    for key, raw in environ.items():
        if not key.startswith(ENV_PREFIX):
            continue
        parts = [p for p in key[len(ENV_PREFIX):].split("__") if p]
        if not parts:
            continue
        parts = [_env_key(p) for p in parts]
        node = out
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = y.load(raw) if raw.strip() else raw
    return out


def _env_key(part: str) -> str:
    head, *rest = part.lower().split("_")
    return head + "".join(r.title() for r in rest)


class ConfigError(ValueError):
    """The config file cannot be used; the message says where and why."""


def describe_config_error(exc: Exception) -> str:
    """One readable line per problem, without library jargon."""
    if isinstance(exc, ValidationError):
        lines = []
        for e in exc.errors():
            where = ".".join(str(x) for x in e["loc"]) or "(top level)"
            got = e.get("input")
            shown = "" if isinstance(got, dict | list) or e["type"] == "extra_forbidden" else f" (got {got!r})"
            msg = "unknown setting (check the spelling)" if e["type"] == "extra_forbidden" else e["msg"]
            lines.append(f"{where}: {msg}{shown}")
        return "\n  ".join(lines)
    return str(exc)


class ConfigManager:
    """Holds the effective config and knows where each layer came from."""

    def __init__(self, path: str | Path | None, profiles_dir: str | Path | None = None,
                 environ: dict[str, str] | None = None) -> None:
        self.path = Path(path) if path else None
        self.profiles_dir = Path(profiles_dir) if profiles_dir else (self.path.parent / "profiles" if self.path else None)
        self.environ = environ
        self.runtime: dict[str, Any] = {}
        self.file_data: dict[str, Any] = {}
        self.config = SimConfig()
        self.reload()

    # -- layers -------------------------------------------------------------
    def _read_file(self) -> dict[str, Any]:
        if not self.path or not self.path.exists():
            return {}
        return self._load_yaml(self.path)

    @staticmethod
    def _load_yaml(path: Path) -> dict[str, Any]:
        try:
            with path.open() as fh:
                data = _yaml().load(fh) or {}
        except YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            at = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
            raise ConfigError(f"{path} is not valid YAML{at}: {getattr(exc, 'problem', None) or exc}") from exc
        except OSError as exc:
            raise ConfigError(f"cannot read {path}: {exc.strerror or exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"{path} must hold settings (key: value lines), not a {'list' if isinstance(data, list) else type(data).__name__}")
        return _plain(data)

    def _profile(self, name: str | None) -> dict[str, Any]:
        if not name or not self.profiles_dir:
            return {}
        p = self.profiles_dir / f"{name}.yaml"
        if not p.exists():
            raise ConfigError(f"profile '{name}' not found at {p}")
        return self._load_yaml(p)

    def build(self, runtime: dict[str, Any] | None = None) -> SimConfig:
        data = self.file_data
        env = env_overrides(self.environ)
        profile = (runtime or {}).get("profile") or env.get("profile") or data.get("profile")
        merged = deep_merge(data, self._profile(profile))
        merged = deep_merge(merged, env)
        merged = deep_merge(merged, runtime if runtime is not None else self.runtime)
        return SimConfig.model_validate(_expand_env(merged))

    def reload(self) -> SimConfig:
        self.file_data = self._read_file()
        self.config = self.build()
        return self.config

    def patch(self, changes: dict[str, Any]) -> SimConfig:
        """Apply runtime overrides (validated before they take effect)."""
        candidate = deep_merge(self.runtime, changes)
        cfg = self.build(candidate)
        self.runtime = candidate
        self.config = cfg
        return cfg

    def clear_runtime(self) -> SimConfig:
        self.runtime = {}
        self.config = self.build()
        return self.config

    def save(self) -> Path:
        """Write runtime overrides back into the YAML file, keeping comments."""
        if not self.path:
            raise ValueError("no config file path")
        y = _yaml()
        if self.path.exists():
            with self.path.open() as fh:
                doc = y.load(fh) or {}
        else:
            doc = {}
        _merge_into_commented(doc, self.runtime)
        SimConfig.model_validate(_expand_env(deep_merge(_plain(doc), {})))
        buf = io.StringIO()
        y.dump(doc, buf)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(buf.getvalue())
        self.runtime = {}
        self.reload()
        return self.path

    def origins(self) -> dict[str, str]:
        """Flat map of dotted key -> layer that set it (file/profile/env/runtime)."""
        out: dict[str, str] = {}
        profile_name = self.runtime.get("profile") or self.file_data.get("profile")
        layers = [("file", self.file_data), ("profile", self._profile(profile_name) if profile_name else {}),
                  ("env", env_overrides(self.environ)), ("runtime", self.runtime)]
        for name, layer in layers:
            for k in _flatten(layer):
                out[k] = name
        return out


def _flatten(d: dict[str, Any], prefix: str = "") -> list[str]:
    keys: list[str] = []
    for k, v in d.items():
        full = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            keys += _flatten(v, full)
        else:
            keys.append(full)
    return keys


def _merge_into_commented(doc: Any, changes: dict[str, Any]) -> None:
    for k, v in changes.items():
        if isinstance(v, dict) and isinstance(doc.get(k), dict):
            _merge_into_commented(doc[k], v)
        else:
            doc[k] = v
