#!/usr/bin/env python3
"""Hermetic tests for modules/development/scripts/apply_quality_gates.py. Run
from the repo root:
    python modules/development/scripts/test_apply_gates.py

Builds temp fixture roots (a copied apply script + a current quality-gates.json
and a proposed one) pointed at via GIGACODE_ROOT; the real module tree is never
touched. The development preflight step is skipped via the
GIGACODE_APPLY_SKIP_PREFLIGHT test seam, except the dedicated preflight-failure
test which supplies a failing test_preflight.py stub.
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
    "lint": {"command": "./gradlew detekt", "applies_to": ["**/*.kt"],
             "timeout_seconds": 180},
    "build": {"command": "./gradlew build -x test", "timeout_seconds": 600},
    "test": {"command": "./gradlew test",
             "single_command": "./gradlew test --tests {test_id}", "env": {}},
    "test_globs": ["**/*Test.kt"],
}
QG_PROPOSED = {
    "lint": {"command": "./gradlew detekt ktlintCheck", "applies_to": ["**/*.kt"],
             "timeout_seconds": 180},
    "build": {"command": "./gradlew build", "timeout_seconds": 600},
    "test": {"command": "./gradlew test",
             "single_command": "./gradlew test --tests {test_id}", "env": {}},
    "test_globs": ["**/*Test.kt", "**/test_*.py"],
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
    """Temp root: copied apply script + current + proposed quality-gates."""
    tmp = tempfile.mkdtemp(prefix="gigacode-apply-dev-")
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
        rc, out, err = run_apply(fix, "--confirm",
                                 env={"GIGACODE_APPLY_SKIP_PREFLIGHT": "1"})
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
        check("no-confirm refusal wording", "отказ" in (out + err),
              out + err)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_absent_proposed():
    fix = build_fixture()
    try:
        os.remove(os.path.join(fix, "quality-gates.proposed.json"))
        rc, out, err = run_apply(fix, "--confirm",
                                 env={"GIGACODE_APPLY_SKIP_PREFLIGHT": "1"})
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
        bad["test"]["command"] = ""
        _write(fix, "quality-gates.proposed.json", json.dumps(bad))
        rc, out, err = run_apply(fix, "--confirm")
        check("invalid exit 1", rc == 1, f"rc={rc} out={out} err={err}")
        check("invalid target untouched", read_qg(fix) == QG_CURRENT, read_qg(fix))
        check("invalid names test.command", "test.command" in (out + err), out + err)

        bad = copy.deepcopy(QG_PROPOSED)
        bad["test"]["single_command"] = "./gradlew test --tests"
        _write(fix, "quality-gates.proposed.json", json.dumps(bad))
        rc, out, err = run_apply(fix, "--confirm")
        check("invalid-no-tid exit 1", rc == 1, f"rc={rc} out={out} err={err}")
        check("invalid-no-tid untouched", read_qg(fix) == QG_CURRENT, read_qg(fix))
        check("invalid-no-tid names {test_id}", "{test_id}" in (out + err), out + err)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_preflight_failure_restores():
    """A failing test_preflight (stub exits 1) must roll the apply back and exit
    1, leaving the previous quality-gates.json in place but the backup kept."""
    fix = build_fixture()
    try:
        _write(fix, ".gigacode/hooks/gates/test_preflight.py",
               "import sys\nsys.exit(1)\n")
        rc, out, err = run_apply(fix, "--confirm")
        check("preflight fail exit 1", rc == 1, f"rc={rc} out={out} err={err}")
        check("preflight fail restored", read_qg(fix) == QG_CURRENT, read_qg(fix))
        check("preflight fail names failure", "preflight" in (out + err).lower(),
              out + err)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_preflight_failure_no_previous():
    """A failing preflight when NO quality-gates.json existed before the apply:
    no backup was written, so restore means DELETE the just-written file — not a
    crash on copy2 of a nonexistent backup. Exit 1, no traceback, file gone."""
    fix = build_fixture()
    try:
        os.remove(os.path.join(fix, ".gigacode", "quality-gates.json"))
        _write(fix, ".gigacode/hooks/gates/test_preflight.py",
               "import sys\nsys.exit(1)\n")
        rc, out, err = run_apply(fix, "--confirm")
        check("preflight-no-prev exit 1", rc == 1,
              f"rc={rc} out={out} err={err}")
        check("preflight-no-prev no traceback",
              "Traceback" not in (out + err), out + err)
        check("preflight-no-prev qg absent",
              not os.path.isfile(os.path.join(fix, ".gigacode",
                                              "quality-gates.json")),
              "quality-gates.json should have been removed on restore")
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_non_dict_proposed_root():
    """A proposed root that is NOT an object (`[]`, `"x"`, 42) must fail
    validation cleanly (exit 1, no traceback), leaving the target untouched."""
    for raw in (b"[]", b'"x"', b"42"):
        fix = build_fixture()
        try:
            _write(fix, "quality-gates.proposed.json", raw)
            rc, out, err = run_apply(fix, "--confirm",
                                     env={"GIGACODE_APPLY_SKIP_PREFLIGHT": "1"})
            check("non-dict-root exit 1", rc == 1,
                  f"rc={rc} out={out} err={err}")
            check("non-dict-root no traceback",
                  "Traceback" not in (out + err), out + err)
            check("non-dict-root names root", "корень" in (out + err), out + err)
            check("non-dict-root untouched", read_qg(fix) == QG_CURRENT,
                  read_qg(fix))
        finally:
            shutil.rmtree(fix, ignore_errors=True)


def test_clean_code_non_dict():
    """A proposed clean_code that is not a dict must fail validation cleanly
    (exit 1), never apply, and name the key."""
    fix = build_fixture()
    try:
        bad = copy.deepcopy(QG_PROPOSED)
        bad["clean_code"] = "max_file_lines: 400"
        _write(fix, "quality-gates.proposed.json", json.dumps(bad))
        rc, out, err = run_apply(fix, "--confirm",
                                 env={"GIGACODE_APPLY_SKIP_PREFLIGHT": "1"})
        check("clean_code-non-dict exit 1", rc == 1, f"rc={rc} out={out} err={err}")
        check("clean_code-non-dict untouched", read_qg(fix) == QG_CURRENT, read_qg(fix))
        check("clean_code-non-dict names clean_code", "clean_code" in (out + err),
              out + err)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_clean_code_absent_advisory():
    """A proposed profile WITHOUT clean_code applies fine (exit 0) but prints an
    advisory that gate_clean_code will use defaults (warn, not failure)."""
    fix = build_fixture()
    try:
        rc, out, err = run_apply(fix, "--confirm",
                                 env={"GIGACODE_APPLY_SKIP_PREFLIGHT": "1"})
        check("clean_code-absent exit 0", rc == 0, f"rc={rc} out={out} err={err}")
        check("clean_code-absent applied", read_qg(fix) == QG_PROPOSED, read_qg(fix))
        check("clean_code-absent advisory", "clean_code" in out
              and "дефолтные" in out, out)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_diff_mentions_change():
    fix = build_fixture()
    try:
        rc, out, err = run_apply(fix, "--confirm",
                                 env={"GIGACODE_APPLY_SKIP_PREFLIGHT": "1"})
        check("diff exit 0", rc == 0, f"rc={rc} out={out} err={err}")
        check("diff mentions changed line",
              any(l.startswith("+") and "ktlintCheck" in l
                  for l in out.splitlines()), out)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def main():
    for fn in (test_apply_valid, test_missing_confirm, test_absent_proposed,
               test_invalid_schema, test_preflight_failure_restores,
               test_preflight_failure_no_previous, test_non_dict_proposed_root,
               test_clean_code_non_dict, test_clean_code_absent_advisory,
               test_diff_mentions_change):
        fn()
    print(f"\nAll {PASSED} apply-gates checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
