#!/usr/bin/env python3
"""Opt an analytics profile into or out of the Serena integration.

enable/disable rewrites settings.json with two-space indentation, so a
round-trip normalises formatting (the committed analytics baseline uses compact
one-line hook wrappers that json.dump(indent=2) expands). Semantics and the
--event= launcher syntax are preserved byte-for-byte; only whitespace differs.
"""
import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path

MANAGED_SERVER = {"command": "serena", "args": ["start-mcp-server", "--context", "ide", "--project-from-cwd"]}
MANAGED_HOOKS = (
    ("SessionStart", "", "serena-hooks activate --client=claude-code", 10000),
    ("PreToolUse", "", "serena-hooks remind --client=claude-code", 5000),
    ("PreToolUse", "mcp__serena__*", "serena-hooks auto-approve --client=claude-code", 5000),
    ("SessionEnd", "", "serena-hooks cleanup --client=claude-code", 5000),
)
DISABLED, ENABLED, INCONSISTENT = "disabled", "enabled", "inconsistent"
CHANGED, UNCHANGED, MISSING_EXECUTABLE = "changed", "unchanged", "missing_executable"
DEFAULT_SETTINGS = Path(__file__).resolve().parents[1] / ".gigacode" / "settings.json"


def managed_wrapper(matcher, command, timeout):
    return {"matcher": matcher, "async": True, "hooks": [{"type": "command", "command": command, "timeout": timeout}]}


def expected_wrappers():
    return {(event, json.dumps(managed_wrapper(matcher, command, timeout), sort_keys=True)) for event, matcher, command, timeout in MANAGED_HOOKS}


def valid_settings_shape(settings):
    if not isinstance(settings, dict):
        return False
    servers, hooks = settings.get("mcpServers", {}), settings.get("hooks", {})
    if not isinstance(servers, dict) or not isinstance(hooks, dict):
        return False
    return all(isinstance(entries, list) and all(isinstance(entry, dict) and isinstance(entry.get("hooks"), list) and all(isinstance(wrapper, dict) for wrapper in entry["hooks"]) for entry in entries) for entries in hooks.values())


def iter_wrappers(settings):
    for event, entries in settings.get("hooks", {}).items():
        for entry in entries:
            for wrapper in entry.get("hooks", []):
                yield event, entry, wrapper


def serena_hook_records(settings):
    return [(event, entry, wrapper) for event, entry, wrapper in iter_wrappers(settings) if isinstance(wrapper.get("command"), str) and wrapper["command"].startswith("serena-hooks ")]


def classify(settings):
    if not valid_settings_shape(settings):
        return INCONSISTENT
    servers = settings.get("mcpServers", {})
    records = serena_hook_records(settings)
    if "serena" not in servers and not records:
        return DISABLED
    if servers.get("serena") != MANAGED_SERVER:
        return INCONSISTENT
    expected = expected_wrappers()
    actual = [(event, json.dumps(entry, sort_keys=True)) for event, entry, _wrapper in records]
    if any(signature not in expected for signature in actual):
        return INCONSISTENT
    return ENABLED if len(actual) == len(expected) and set(actual) == expected else INCONSISTENT


def load_settings(path):
    with Path(path).open(encoding="utf-8-sig") as source:
        return json.load(source)


def save_settings(path, settings):
    path, temporary = Path(path), None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as out:
            temporary = Path(out.name)
            json.dump(settings, out, ensure_ascii=False, indent=2)
            out.write("\n")
        if path.exists():
            os.chmod(temporary, path.stat().st_mode)
        os.replace(temporary, path)
    except Exception:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise


def add_managed_hooks(settings):
    hooks = settings.setdefault("hooks", {})
    for event, matcher, command, timeout in MANAGED_HOOKS:
        hooks.setdefault(event, []).append(managed_wrapper(matcher, command, timeout))


def remove_managed_hooks(settings):
    hooks = settings.get("hooks", {})
    for event, matcher, command, timeout in MANAGED_HOOKS:
        wrapper = managed_wrapper(matcher, command, timeout)
        hooks[event] = [entry for entry in hooks.get(event, []) if entry != wrapper]
        if not hooks[event]:
            del hooks[event]


def enable(path=DEFAULT_SETTINGS, which=shutil.which):
    if not which("serena") or not which("serena-hooks"):
        return MISSING_EXECUTABLE
    settings = load_settings(path)
    state = classify(settings)
    if state in (INCONSISTENT, ENABLED):
        return state if state == INCONSISTENT else UNCHANGED
    settings.setdefault("mcpServers", {})["serena"] = MANAGED_SERVER
    add_managed_hooks(settings)
    save_settings(path, settings)
    return CHANGED


def disable(path=DEFAULT_SETTINGS):
    settings = load_settings(path)
    state = classify(settings)
    if state in (INCONSISTENT, DISABLED):
        return state if state == INCONSISTENT else UNCHANGED
    del settings["mcpServers"]["serena"]
    remove_managed_hooks(settings)
    save_settings(path, settings)
    return CHANGED


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "enable", "disable"))
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    args = parser.parse_args(argv)
    try:
        result = classify(load_settings(args.settings)) if args.action == "status" else (enable(args.settings) if args.action == "enable" else disable(args.settings))
    except (ValueError, OSError) as error:
        print(f"Error: {error}")
        return 2
    print(result)
    if result == CHANGED:
        print("Restart Qwen/GigaCode session to apply the configuration.")
    return 2 if result == MISSING_EXECUTABLE else 3 if result == INCONSISTENT else 0


if __name__ == "__main__":
    raise SystemExit(main())
