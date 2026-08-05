#!/usr/bin/env python3
"""Resolver, env-merge, and run_command(cwd/env) tests. Run from repo root:
    python scripts/test_test_dispatch.py
Uses a temp dir as GIGACODE_ROOT (same fixture idiom as test_bug_flow.py)."""
import json
import os
import sys
import tempfile

HOOKS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     ".gigacode", "hooks", "gates")
sys.path.insert(0, HOOKS)
import _lib  # noqa: E402

PASSED = 0


def check(name, condition, detail=""):
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


class root_at:
    def __init__(self, tmp):
        self.tmp = tmp
    def __enter__(self):
        self._orig = os.environ.get("GIGACODE_ROOT")
        os.environ["GIGACODE_ROOT"] = self.tmp
        return self
    def __exit__(self, *exc):
        if self._orig is None:
            os.environ.pop("GIGACODE_ROOT", None)
        else:
            os.environ["GIGACODE_ROOT"] = self._orig


def test_run_command_env_injected():
    tmp = tempfile.mkdtemp(prefix="dispatch-test-")
    with root_at(tmp):
        # python -c prints an env var we injected; rc 0 and tail carries value
        rc, tail = _lib.run_command(
            'python -c "import os;print(os.environ.get(\'GC_TEST_VAR\',\'MISSING\'))"',
            30, env={**os.environ, "GC_TEST_VAR": "injected"})
    check("run_command_env_injected", rc == 0 and "injected" in tail, tail)


def test_run_command_cwd_escape_rejected():
    tmp = tempfile.mkdtemp(prefix="dispatch-test-")
    with root_at(tmp):
        rc, tail = _lib.run_command("python -c \"print(1)\"", 30, cwd="../outside")
    check("run_command_cwd_escape_rejected", rc == -1 and "escapes" in tail, tail)


def test_run_command_cwd_applied():
    tmp = tempfile.mkdtemp(prefix="dispatch-test-")
    sub = os.path.join(tmp, "sub")
    os.makedirs(sub)
    with root_at(tmp):
        rc, tail = _lib.run_command(
            'python -c "import os;print(os.path.basename(os.getcwd()))"',
            30, cwd="sub")
    check("run_command_cwd_applied", rc == 0 and "sub" in tail, tail)


def _cfg():
    return {
        "env": {"TZ": "UTC"},
        "env_passthrough": ["GC_SECRET"],
        "reactor": {
            "command": "mvn -q -pl {modules} -amd test",
            "modules": [
                {"name": "core", "coordinate": ":core", "path": "core/"},
                {"name": "web", "coordinate": ":web", "path": "web/",
                 "env": {"SELENIUM_HEADLESS": "1"}, "depends_on": ["core"]},
            ],
        },
    }


def test_module_for_path_longest_prefix():
    cfg = _cfg()
    m = _lib.module_for_path("web/src/main/App.java", cfg)
    check("module_for_path", m and m["name"] == "web", m)
    check("module_for_path_unmapped", _lib.module_for_path("docs/x.md", cfg) is None)


def test_build_test_env_layers():
    cfg = _cfg()
    os.environ["GC_SECRET"] = "s3cr3t"
    try:
        env = _lib.build_test_env(cfg, _lib.module_by_name(cfg, "web"))
    finally:
        os.environ.pop("GC_SECRET", None)
    check("env_global", env.get("TZ") == "UTC", env.get("TZ"))
    check("env_module", env.get("SELENIUM_HEADLESS") == "1")
    check("env_passthrough", env.get("GC_SECRET") == "s3cr3t")


def test_injected_env_keys_names_only():
    cfg = _cfg()
    keys = _lib.injected_env_keys(cfg, _lib.module_by_name(cfg, "web"))
    check("injected_keys", set(keys) == {"TZ", "SELENIUM_HEADLESS", "GC_SECRET"},
          keys)


def test_module_for_path_traversal_not_matched():
    cfg = _cfg()
    check("module_for_path_traversal",
          _lib.module_for_path("../web/src/main/App.java", cfg) is None,
          "traversal path must not resolve to a module")


def test_module_for_path_dotdir_preserved():
    cfg = _cfg()
    check("module_for_path_dotdir",
          _lib.module_for_path(".github/web/ci.yml", cfg) is None,
          "leading dot-dir must not be stripped into a module match")


def test_injected_keys_skips_nonstr_value():
    cfg = {"env": {"BAD": 123, "GOOD": "1"}}
    check("injected_keys_str_only",
          _lib.injected_env_keys(cfg) == ["GOOD"], _lib.injected_env_keys(cfg))


def _write_qg(tmp, test_block):
    d = os.path.join(tmp, ".gigacode")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "quality-gates.json"), "w", encoding="utf-8") as h:
        json.dump({"test": test_block}, h)


def test_resolve_paths_reactor():
    tmp = tempfile.mkdtemp(prefix="dispatch-test-")
    _write_qg(tmp, {**_cfg()})
    with root_at(tmp):
        sel = _lib.resolve_test_selection(["web/src/main/App.java"])
    check("resolve_mode_reactor", sel["mode"] == "reactor", sel)
    check("resolve_coord_web_and_core",
          set(sel["coordinates"]) >= {":web"}, sel["coordinates"])
    check("resolve_cmd_substituted", "{modules}" not in sel["command"], sel["command"])


def test_resolve_unmapped_falls_back_to_full():
    tmp = tempfile.mkdtemp(prefix="dispatch-test-")
    block = {**_cfg(), "command": "mvn -q test"}
    _write_qg(tmp, block)
    with root_at(tmp):
        sel = _lib.resolve_test_selection(["unmapped/Thing.java"])
    check("resolve_fallback_full", sel["mode"] == "full", sel)
    check("resolve_fallback_cmd", sel["command"] == "mvn -q test", sel["command"])


def test_resolve_override_all():
    tmp = tempfile.mkdtemp(prefix="dispatch-test-")
    _write_qg(tmp, {**_cfg(), "command": "mvn -q test"})
    with root_at(tmp):
        sel = _lib.resolve_test_selection(["web/src/App.java"], override="all")
    check("resolve_override_all", sel["mode"] == "full", sel)


def test_resolve_override_list():
    tmp = tempfile.mkdtemp(prefix="dispatch-test-")
    _write_qg(tmp, {**_cfg(), "command": "mvn -q test"})
    with root_at(tmp):
        sel = _lib.resolve_test_selection(["docs/x.md"], override="core")
    check("resolve_override_list", sel["mode"] == "reactor"
          and sel["coordinates"] == [":core"], sel)


def test_resolve_no_test_command():
    tmp = tempfile.mkdtemp(prefix="dispatch-test-")
    _write_qg(tmp, {})
    with root_at(tmp):
        sel = _lib.resolve_test_selection(["web/src/App.java"])
    check("resolve_none", sel["mode"] == "none" and sel["command"] is None, sel)


def test_resolve_flat_command_no_reactor():
    tmp = tempfile.mkdtemp(prefix="dispatch-test-")
    _write_qg(tmp, {"command": "mvn -q test"})  # NO reactor key
    with root_at(tmp):
        sel = _lib.resolve_test_selection(["web/src/App.java"])
    check("resolve_flat_no_reactor_full",
          sel["mode"] == "full" and sel["command"] == "mvn -q test", sel)


def test_reactor_module_missing_coordinate_falls_back_full():
    tmp = tempfile.mkdtemp(prefix="dispatch-test-")
    _write_qg(tmp, {"command": "mvn -q test", "reactor": {
        "command": "mvn -q -pl {modules} -amd test",
        "modules": [{"name": "web", "path": "web/"}]}})  # NO coordinate
    with root_at(tmp):
        sel = _lib.resolve_test_selection(["web/src/App.java"])
    check("missing_coord_full", sel["mode"] == "full", sel)


def main():
    test_run_command_env_injected()
    test_run_command_cwd_escape_rejected()
    test_run_command_cwd_applied()
    test_module_for_path_longest_prefix()
    test_build_test_env_layers()
    test_injected_env_keys_names_only()
    test_module_for_path_traversal_not_matched()
    test_module_for_path_dotdir_preserved()
    test_injected_keys_skips_nonstr_value()
    test_resolve_paths_reactor()
    test_resolve_unmapped_falls_back_to_full()
    test_resolve_override_all()
    test_resolve_override_list()
    test_resolve_no_test_command()
    test_resolve_flat_command_no_reactor()
    test_reactor_module_missing_coordinate_falls_back_full()
    print(f"\nAll {PASSED} dispatch checks passed")


if __name__ == "__main__":
    main()
