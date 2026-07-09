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


def test_suite_misconfig_exit_nonzero():
    tmp = _repo({})  # no command, no reactor
    p = _run(tmp, "--suite", "--all")
    check("suite_misconfig_nonzero", p.returncode != 0, p.returncode)


def _bug_repo(single_cmd, modules_block=None):
    tmp = _repo({"single_command": single_cmd,
                 **({"reactor": modules_block} if modules_block else {})})
    slug = os.path.join(tmp, "docs", "development", "demo")
    os.makedirs(slug)
    with open(os.path.join(slug, "intake.json"), "w", encoding="utf-8") as h:
        json.dump({"task_type": "bug", "modules": ["web"]}, h)
    with open(os.path.join(slug, "repro-request.json"), "w", encoding="utf-8") as h:
        json.dump({"test_id": "T#x", "test_files": ["t.java"], "module": "web"}, h)
    open(os.path.join(tmp, "t.java"), "w").close()
    return tmp


def test_repro_preflight_classifies_and_writes_nothing():
    block = {"command": "x", "modules": [
        {"name": "web", "coordinate": ":web", "path": "."}]}
    red = _bug_repo("python -c \"exit(1)\"", block)
    p = _run(red, "--repro", "demo")
    check("repro_wouldbe_red", "would-be-red" in p.stdout, p.stdout)
    notred = _bug_repo("python -c \"exit(0)\"", block)
    check("repro_not_red", "not-red" in _run(notred, "--repro", "demo").stdout)
    check("repro_no_fact_written",
          not os.path.exists(os.path.join(red, "docs", "development", "demo",
                                          "repro.json")))


def main():
    test_dry_run_prints_keys_not_values()
    test_suite_pass_and_fail_exit_codes()
    test_preflight_writes_no_verdict()
    test_suite_misconfig_exit_nonzero()
    test_repro_preflight_classifies_and_writes_nothing()
    print(f"\nAll {PASSED} preflight checks passed")


if __name__ == "__main__":
    main()
