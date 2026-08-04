#!/usr/bin/env python3
"""Executable contract for the development Serena opt-in profile."""
import argparse
import importlib
import json
import shutil
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
EXPECTED_SERVER = {
    "command": "serena",
    "args": ["start-mcp-server", "--context", "ide", "--project-from-cwd"],
}


def fixture_settings(manager, allow_enabled_profile=False):
    tmp = tempfile.TemporaryDirectory(prefix="dev-serena-profile-")
    path = Path(tmp.name) / "settings.json"
    shutil.copy(ROOT / ".gigacode" / "settings.json", path)
    if allow_enabled_profile:
        state = manager.classify(settings_at(path))
        assert state != manager.INCONSISTENT
        if state == manager.ENABLED:
            assert manager.disable(path) == manager.CHANGED
    return tmp, path


def settings_at(path):
    return json.loads(path.read_text("utf-8"))


def serena_hook_entries(settings):
    return [
        wrapper
        for event in settings["hooks"].values()
        for entry in event
        for wrapper in entry.get("hooks", [])
        if wrapper.get("command", "").startswith("serena-hooks ")
    ]


def run_hook_entries(settings):
    return [
        wrapper
        for event in settings["hooks"].values()
        for entry in event
        for wrapper in entry.get("hooks", [])
        if "run-hook.cjs" in wrapper.get("command", "")
    ]


def test_baseline_has_no_serena_bootstrap():
    settings = settings_at(ROOT / ".gigacode" / "settings.json")
    assert "serena" not in settings.get("mcpServers", {})
    assert "serena-hooks" not in json.dumps(settings["hooks"])


def test_enable_without_binaries_preserves_file(manager, allow_enabled_profile=False):
    tmp, path = fixture_settings(manager, allow_enabled_profile)
    try:
        before = path.read_bytes()
        assert manager.enable(path, which=lambda name: None) == manager.MISSING_EXECUTABLE
        assert path.read_bytes() == before
    finally:
        tmp.cleanup()


def test_enable_disable_are_idempotent_and_preserve_unrelated_configuration(manager, allow_enabled_profile=False):
    tmp, path = fixture_settings(manager, allow_enabled_profile)
    try:
        before = settings_at(path)
        expected_run_hooks = run_hook_entries(before)
        expected_context7 = before["mcpServers"]["context7"]
        present = lambda name: "C:/tools/" + name

        assert manager.enable(path, which=present) == manager.CHANGED
        enabled = settings_at(path)
        assert manager.classify(enabled) == manager.ENABLED
        assert enabled["mcpServers"]["serena"] == EXPECTED_SERVER
        assert len([name for name in enabled["mcpServers"] if name == "serena"]) == 1
        assert len(serena_hook_entries(enabled)) == 4

        assert manager.enable(path, which=present) == manager.UNCHANGED
        assert manager.disable(path) == manager.CHANGED
        disabled = settings_at(path)
        assert manager.classify(disabled) == manager.DISABLED
        assert "serena" not in disabled["mcpServers"]
        assert serena_hook_entries(disabled) == []
        assert disabled["mcpServers"]["context7"] == expected_context7
        assert run_hook_entries(disabled) == expected_run_hooks
        assert manager.disable(path) == manager.UNCHANGED
    finally:
        tmp.cleanup()


def test_custom_serena_configuration_is_inconsistent_and_unchanged(manager, allow_enabled_profile=False):
    tmp, path = fixture_settings(manager, allow_enabled_profile)
    try:
        settings = settings_at(path)
        settings["mcpServers"]["serena"] = {"command": "custom-serena"}
        path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        before = path.read_bytes()

        assert manager.classify(settings_at(path)) == manager.INCONSISTENT
        assert manager.enable(path, which=lambda name: "C:/tools/" + name) == manager.INCONSISTENT
        assert path.read_bytes() == before
        assert manager.disable(path) == manager.INCONSISTENT
        assert path.read_bytes() == before
    finally:
        tmp.cleanup()


def test_malformed_hook_structure_is_inconsistent_and_unchanged(manager, allow_enabled_profile=False):
    tmp, path = fixture_settings(manager, allow_enabled_profile)
    try:
        settings = settings_at(path)
        settings["mcpServers"]["serena"] = EXPECTED_SERVER
        settings["hooks"]["SessionStart"] = [{"hooks": None}]
        path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        before = path.read_bytes()

        assert manager.classify(settings_at(path)) == manager.INCONSISTENT
        assert manager.enable(path, which=lambda name: "C:/tools/" + name) == manager.INCONSISTENT
        assert path.read_bytes() == before
        assert manager.disable(path) == manager.INCONSISTENT
        assert path.read_bytes() == before
        assert manager.main(["status", "--settings", str(path)]) == 3
    finally:
        tmp.cleanup()

def test_hook_entry_missing_hooks_is_inconsistent_and_unchanged(manager, allow_enabled_profile=False):
    tmp, path = fixture_settings(manager, allow_enabled_profile)
    try:
        settings = settings_at(path)
        settings["mcpServers"]["serena"] = EXPECTED_SERVER
        settings["hooks"]["SessionStart"] = [{}]
        path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        before = path.read_bytes()

        assert manager.classify(settings_at(path)) == manager.INCONSISTENT
        assert manager.enable(path, which=lambda name: "C:/tools/" + name) == manager.INCONSISTENT
        assert path.read_bytes() == before
        assert manager.disable(path) == manager.INCONSISTENT
        assert path.read_bytes() == before
        assert manager.main(["status", "--settings", str(path)]) == 3
    finally:
        tmp.cleanup()

def test_invalid_json_reports_error_and_preserves_file(manager, allow_enabled_profile=False):
    tmp, path = fixture_settings(manager, allow_enabled_profile)
    try:
        path.write_text("{", encoding="utf-8")
        before = path.read_bytes()

        assert manager.main(["status", "--settings", str(path)]) == 2
        assert path.read_bytes() == before
    finally:
        tmp.cleanup()

def test_non_utf8_file_reports_error_and_preserves_file(manager, allow_enabled_profile=False):
    tmp, path = fixture_settings(manager, allow_enabled_profile)
    try:
        path.write_bytes(b"\xff\xfe\x00\x01 not utf-8 \xff")
        before = path.read_bytes()

        assert manager.main(["status", "--settings", str(path)]) == 2
        assert path.read_bytes() == before
    finally:
        tmp.cleanup()

def test_bom_prefixed_settings_loads(manager, allow_enabled_profile=False):
    tmp, path = fixture_settings(manager, allow_enabled_profile)
    try:
        settings = settings_at(path)
        path.write_bytes(b"\xef\xbb\xbf" + json.dumps(settings).encode("utf-8"))

        assert manager.main(["status", "--settings", str(path)]) == 0
        assert manager.classify(manager.load_settings(path)) == manager.DISABLED
    finally:
        tmp.cleanup()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-enabled-profile", action="store_true")
    args = parser.parse_args(argv)

    if not args.allow_enabled_profile:
        test_baseline_has_no_serena_bootstrap()
    sys.path.insert(0, str(SCRIPTS))
    manager = importlib.import_module("configure_serena")
    test_enable_without_binaries_preserves_file(manager, args.allow_enabled_profile)
    test_enable_disable_are_idempotent_and_preserve_unrelated_configuration(manager, args.allow_enabled_profile)
    test_custom_serena_configuration_is_inconsistent_and_unchanged(manager, args.allow_enabled_profile)
    test_invalid_json_reports_error_and_preserves_file(manager, args.allow_enabled_profile)
    test_non_utf8_file_reports_error_and_preserves_file(manager, args.allow_enabled_profile)
    test_bom_prefixed_settings_loads(manager, args.allow_enabled_profile)
    test_malformed_hook_structure_is_inconsistent_and_unchanged(manager, args.allow_enabled_profile)
    test_hook_entry_missing_hooks_is_inconsistent_and_unchanged(manager, args.allow_enabled_profile)
    print("All Serena profile contract checks passed")


if __name__ == "__main__":
    main()
