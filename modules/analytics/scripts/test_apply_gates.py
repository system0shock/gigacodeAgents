#!/usr/bin/env python3
"""Hermetic tests for modules/analytics/scripts/apply_quality_gates.py. Run from
the repo root:
    python modules/analytics/scripts/test_apply_gates.py

Builds temp fixture roots (a copied apply script + a current quality-gates.json
and a proposed one) pointed at via GIGACODE_ROOT; the real module tree is never
touched. Analytics has no preflight step, so no seam is needed.
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile

# UTF-8 stdio so failure messages quoting Russian output survive any host locale.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
APPLY = os.path.join(SCRIPT_DIR, "apply_quality_gates.py")
PASSED = 0

QG_CURRENT = {
    "final_validators": [
        {"name": "openapi-rest", "command": "",
         "applies_to": ["analytics/api/rest/**/*.yaml"], "timeout": 60},
    ],
    "openspec_validate": {"command": "openspec validate --specs --strict",
                          "timeout": 120},
}
QG_PROPOSED = {
    "final_validators": [
        {"name": "openapi-rest", "command": "spectral lint",
         "applies_to": ["analytics/api/rest/**/*.yaml"], "timeout": 60},
        {"name": "plantuml", "command": "",
         "applies_to": ["architecture/**/*.puml"], "timeout": 60},
    ],
    "openspec_validate": {"command": "openspec validate --specs --strict",
                          "timeout": 120},
}


def check(name, condition, detail=""):
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


def _write(root, rel, content):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(content, bytes) else "w"
    with open(path, mode, encoding=None if isinstance(content, bytes) else "utf-8") as fh:
        fh.write(content)


def build_fixture():
    tmp = tempfile.mkdtemp(prefix="gigacode-apply-an-")
    os.makedirs(os.path.join(tmp, "scripts"), exist_ok=True)
    shutil.copy(APPLY, os.path.join(tmp, "scripts", "apply_quality_gates.py"))
    _write(tmp, ".gigacode/quality-gates.json",
           json.dumps(QG_CURRENT, ensure_ascii=False))
    _write(tmp, "quality-gates.proposed.json",
           json.dumps(QG_PROPOSED, ensure_ascii=False))
    return tmp


def run_apply(fixture, *args, env=None):
    full_env = dict(os.environ)
    full_env["GIGACODE_ROOT"] = fixture
    if env:
        full_env.update(env)
    proc = subprocess.run(
        [sys.executable, os.path.join(fixture, "scripts", "apply_quality_gates.py"),
         *args],
        cwd=fixture, env=full_env, capture_output=True, text=True, encoding="utf-8")
    return proc.returncode, proc.stdout, proc.stderr


def read_qg(fixture):
    with open(os.path.join(fixture, ".gigacode", "quality-gates.json"),
              encoding="utf-8") as fh:
        return json.load(fh)


def test_apply_valid():
    fix = build_fixture()
    try:
        rc, out, err = run_apply(fix, "--confirm")
        check("valid exit 0", rc == 0, f"rc={rc} out={out} err={err}")
        check("valid file written", read_qg(fix) == QG_PROPOSED, read_qg(fix))
        check("valid backup created",
              os.path.isfile(os.path.join(fix, ".gigacode", "tmp",
                                          "quality-gates.backup.json")),
              os.listdir(os.path.join(fix, ".gigacode", "tmp")))
        check("valid reminder", "integrity.py generate" in out, out)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_missing_confirm():
    fix = build_fixture()
    try:
        rc, out, err = run_apply(fix)
        check("no-confirm exit 2", rc == 2, f"rc={rc} out={out} err={err}")
        check("no-confirm nothing written", read_qg(fix) == QG_CURRENT, read_qg(fix))
        check("no-confirm refusal wording", "отказ" in (out + err), out + err)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_absent_proposed():
    fix = build_fixture()
    try:
        os.remove(os.path.join(fix, "quality-gates.proposed.json"))
        rc, out, err = run_apply(fix, "--confirm")
        check("absent exit 1", rc == 1, f"rc={rc} out={out} err={err}")
        check("absent nothing written", read_qg(fix) == QG_CURRENT, read_qg(fix))
        check("absent names file", "quality-gates.proposed.json" in (out + err),
              out + err)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_invalid_schema():
    fix = build_fixture()
    try:
        bad = copy.deepcopy(QG_PROPOSED)
        bad["openspec_validate"]["command"] = ""
        _write(fix, "quality-gates.proposed.json", json.dumps(bad))
        rc, out, err = run_apply(fix, "--confirm")
        check("invalid exit 1", rc == 1, f"rc={rc} out={out} err={err}")
        check("invalid target untouched", read_qg(fix) == QG_CURRENT, read_qg(fix))
        check("invalid names openspec_validate",
              "openspec_validate.command" in (out + err), out + err)

        bad = copy.deepcopy(QG_PROPOSED)
        bad["final_validators"] = "not a list"
        _write(fix, "quality-gates.proposed.json", json.dumps(bad))
        rc, out, err = run_apply(fix, "--confirm")
        check("invalid-fv exit 1", rc == 1, f"rc={rc} out={out} err={err}")
        check("invalid-fv names final_validators",
              "final_validators" in (out + err), out + err)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_diff_mentions_change():
    fix = build_fixture()
    try:
        rc, out, err = run_apply(fix, "--confirm")
        check("diff exit 0", rc == 0, f"rc={rc} out={out} err={err}")
        check("diff mentions changed line",
              any(l.startswith("+") and "spectral lint" in l
                  for l in out.splitlines()), out)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_non_dict_proposed_root():
    """A proposed root that is NOT an object (`[]`, `"x"`, 42) must fail
    validation cleanly (exit 1, no traceback), leaving the target untouched."""
    for raw in (b"[]", b'"x"', b"42"):
        fix = build_fixture()
        try:
            _write(fix, "quality-gates.proposed.json", raw)
            rc, out, err = run_apply(fix, "--confirm")
            check("non-dict-root exit 1", rc == 1,
                  f"rc={rc} out={out} err={err}")
            check("non-dict-root no traceback",
                  "Traceback" not in (out + err), out + err)
            check("non-dict-root names root", "корень" in (out + err), out + err)
            check("non-dict-root untouched", read_qg(fix) == QG_CURRENT,
                  read_qg(fix))
        finally:
            shutil.rmtree(fix, ignore_errors=True)


def main():
    for fn in (test_apply_valid, test_missing_confirm, test_absent_proposed,
               test_invalid_schema, test_non_dict_proposed_root,
               test_diff_mentions_change):
        fn()
    print(f"\nAll {PASSED} apply-gates checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
