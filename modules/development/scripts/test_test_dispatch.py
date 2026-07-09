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


def main():
    test_run_command_env_injected()
    test_run_command_cwd_escape_rejected()
    test_run_command_cwd_applied()
    print(f"\nAll {PASSED} dispatch checks passed")


if __name__ == "__main__":
    main()
