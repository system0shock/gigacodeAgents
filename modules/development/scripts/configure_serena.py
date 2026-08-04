#!/usr/bin/env python3
"""Opt a development profile into or out of the Serena integration."""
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

DISABLED = "disabled"
ENABLED = "enabled"
INCONSISTENT = "inconsistent"
CHANGED = "changed"
UNCHANGED = "unchanged"
MISSING_EXECUTABLE = "missing_executable"
DEFAULT_SETTINGS = Path(__file__).resolve().parents[1] / ".gigacode" / "settings.json"


def managed_wrapper(matcher, command, timeout):
    return {
        "matcher": matcher,
        "async": True,
        "hooks": [{"type": "command", "command": command, "timeout": timeout}],
    }


def expected_wrappers():
    return {
        (event, json.dumps(managed_wrapper(matcher, command, timeout), sort_keys=True))
        for event, matcher, command, timeout in MANAGED_HOOKS
    }


def valid_settings_shape(settings):
    if not isinstance(settings, dict):
        return False
    servers = settings.get("mcpServers", {})
    hooks = settings.get("hooks", {})
    if not isinstance(servers, dict) or not isinstance(hooks, dict):
        return False
    for entries in hooks.values():
        if not isinstance(entries, list):
            return False
        for entry in entries:
            if not isinstance(entry, dict) or "hooks" not in entry or not isinstance(entry["hooks"], list):
                return False
            if any(not isinstance(wrapper, dict) for wrapper in entry["hooks"]):
                return False
    return True


def iter_wrappers(settings):
    for event, entries in settings.get("hooks", {}).items():
        for entry in entries:
            for wrapper in entry.get("hooks", []):
                yield event, entry, wrapper


def serena_hook_records(settings):
    return [
        (event, entry, wrapper)
        for event, entry, wrapper in iter_wrappers(settings)
        if isinstance(wrapper.get("command"), str)
        and wrapper["command"].startswith("serena-hooks ")
    ]


def classify(settings):
    """Return the Serena profile state without changing *settings*."""
    if not valid_settings_shape(settings):
        return INCONSISTENT
    servers = settings.get("mcpServers", {})
    server_present = isinstance(servers, dict) and "serena" in servers
    records = serena_hook_records(settings)
    if not server_present and not records:
        return DISABLED
    if not isinstance(servers, dict) or servers.get("serena") != MANAGED_SERVER:
        return INCONSISTENT

    expected = expected_wrappers()
    actual = []
    for event, entry, _wrapper in records:
        signature = (event, json.dumps(entry, sort_keys=True))
        if signature not in expected:
            return INCONSISTENT
        actual.append(signature)
    return ENABLED if len(actual) == len(expected) and set(actual) == expected else INCONSISTENT


def load_settings(path):
    with Path(path).open(encoding="utf-8-sig") as source:
        return json.load(source)


def save_settings(path, settings):
    path = Path(path)
    temporary = None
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
        entries = hooks.get(event, [])
        hooks[event] = [entry for entry in entries if entry != wrapper]
        if not hooks[event]:
            del hooks[event]


def enable(path=DEFAULT_SETTINGS, which=shutil.which):
    if not which("serena") or not which("serena-hooks"):
        return MISSING_EXECUTABLE
    settings = load_settings(path)
    state = classify(settings)
    if state == INCONSISTENT:
        return INCONSISTENT
    if state == ENABLED:
        return UNCHANGED
    settings.setdefault("mcpServers", {})["serena"] = MANAGED_SERVER
    add_managed_hooks(settings)
    save_settings(path, settings)
    return CHANGED


def disable(path=DEFAULT_SETTINGS):
    settings = load_settings(path)
    state = classify(settings)
    if state == INCONSISTENT:
        return INCONSISTENT
    if state == DISABLED:
        return UNCHANGED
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
        if args.action == "status":
            result = classify(load_settings(args.settings))
        elif args.action == "enable":
            result = enable(args.settings)
        else:
            result = disable(args.settings)
    except (ValueError, OSError) as error:
        print(f"Error: {error}")
        return 2

    print(result)
    if result == CHANGED:
        print("Restart Qwen/GigaCode session to apply the configuration.")
    if result == MISSING_EXECUTABLE:
        return 2
    if result == INCONSISTENT:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
