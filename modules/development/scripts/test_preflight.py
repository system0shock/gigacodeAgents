#!/usr/bin/env python3
"""Preflight CLI tests. Run from repo root: python scripts/test_preflight.py"""
import json
import os
import subprocess
import sys
import tempfile

DEV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI = os.path.join(DEV, ".gigacode", "hooks", "gates", "test_preflight.py")
PASSED = 0


def check(name, condition, detail=""):
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


def _repo(test_block):
    tmp = tempfile.mkdtemp(prefix="preflight-test-")
    d = os.path.join(tmp, ".gigacode")
    os.makedirs(d)
    with open(os.path.join(d, "quality-gates.json"), "w", encoding="utf-8") as h:
        json.dump({"test": test_block}, h)
    return tmp


def _run(tmp, *args):
    env = {**os.environ, "GIGACODE_ROOT": tmp}
    return subprocess.run([sys.executable, CLI, *args], env=env,
                          cwd=tmp, text=True, capture_output=True)


def test_dry_run_prints_keys_not_values():
    tmp = _repo({"command": "python -c \"exit(0)\"",
                 "env": {"TZ": "UTC"}, "env_passthrough": ["GC_SECRET"]})
    os.environ["GC_SECRET"] = "s3cr3t"
    try:
        p = _run(tmp, "--suite", "--all", "--dry-run")
    finally:
        os.environ.pop("GC_SECRET", None)
    check("dry_run_exit0", p.returncode == 0, p.stderr)
    check("dry_run_key_shown", "GC_SECRET" in p.stdout, p.stdout)
    check("dry_run_value_hidden", "s3cr3t" not in p.stdout, p.stdout)


def test_suite_pass_and_fail_exit_codes():
    ok = _repo({"command": "python -c \"exit(0)\""})
    bad = _repo({"command": "python -c \"exit(1)\""})
    check("suite_pass_exit0", _run(ok, "--suite", "--all").returncode == 0)
    check("suite_fail_nonzero", _run(bad, "--suite", "--all").returncode != 0)


def test_preflight_writes_no_verdict():
    tmp = _repo({"command": "python -c \"exit(0)\""})
    _run(tmp, "--suite", "--all")
    vpath = os.path.join(tmp, "docs", "development")
    check("no_verdict_written", not os.path.exists(vpath), vpath)


def main():
    test_dry_run_prints_keys_not_values()
    test_suite_pass_and_fail_exit_codes()
    test_preflight_writes_no_verdict()
    print(f"\nAll {PASSED} preflight checks passed")


if __name__ == "__main__":
    main()
