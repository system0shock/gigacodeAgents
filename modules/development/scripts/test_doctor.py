#!/usr/bin/env python3
"""Hermetic tests for modules/development/scripts/gigacode_doctor.py. Run from
the repo root:
    python modules/development/scripts/test_doctor.py

Builds temp fixture roots that look like an installed development module (a
constructed manifest + a minimal file set; the real module tree is never
touched) and exercises both verdicts. The preflight subprocess is skipped via
the GIGACODE_DOCTOR_SKIP_PREFLIGHT test seam so fixtures need no test_preflight.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

# UTF-8 stdio so the suite is robust regardless of host locale (Windows
# cp1251/cp1252 included); failure messages may quote Russian doctor output.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DOCTOR = os.path.join(SCRIPT_DIR, "gigacode_doctor.py")
PASSED = 0

# Demo Gradle profile (mirrors the real development quality-gates.json shape):
# commands still reference ./gradlew, which the doctor must WARN on (not fail).
QG_DEMO = {
    "lint": {"command": "./gradlew detekt ktlintCheck",
             "applies_to": ["**/*.kt"], "timeout_seconds": 180},
    "build": {"command": "./gradlew build -x test", "timeout_seconds": 600},
    "test": {"command": "./gradlew test",
             "single_command": "./gradlew test --tests {test_id}",
             "env": {}, "env_passthrough": []},
    "test_globs": ["**/*Test.kt", "**/test_*.py"],
    "clean_code": {"max_file_lines": 400, "max_function_lines": 60},
}


def check(name, condition, detail=""):
    # explicit raise (not assert) so python -O cannot neuter the suite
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


def _sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def run_doctor(fixture, *args, env=None):
    """Run the doctor (copied into fixture/scripts) with cwd=fixture. The dev
    doctor's preflight seam is enabled by default (fixtures ship no
    test_preflight.py); callers may override via env."""
    full_env = dict(os.environ)
    full_env["GIGACODE_DOCTOR_SKIP_PREFLIGHT"] = "1"
    if env:
        full_env.update(env)
    proc = subprocess.run(
        [sys.executable, os.path.join(fixture, "scripts", "gigacode_doctor.py"), *args],
        cwd=fixture, env=full_env, capture_output=True, text=True, encoding="utf-8",
    )
    return proc.returncode, proc.stdout, proc.stderr


def build_fixture():
    """Temp installed-module fixture: minimal file set + a constructed manifest
    that lists exactly the files present (the doctor script itself is copied
    in but intentionally NOT listed, so the test isolates doctor logic from the
    doctor's self-hash)."""
    tmp = tempfile.mkdtemp(prefix="gigacode-doctor-dev-")
    entries = {
        "VERSION": ("machine", b"0.1.0\n"),
        ".gigacode/VERSION": ("machine", b"0.1.0\n"),
        ".gigacode/settings.json": ("machine", b"{}\n"),
        ".gigacode/hooks/router.config.json": ("machine", b"{}\n"),
        ".gigacode/stages.json": ("machine", b"{}\n"),
        ".gigacode/quality-gates.json": ("user",
                                         json.dumps(QG_DEMO, ensure_ascii=False).encode("utf-8")),
        ".gitignore": ("merge", b"*.pyc\n__pycache__/\n"),
        "AGENTS.md": ("user", b"# development contract\n"),
    }
    files = {}
    for rel, (cls, content) in entries.items():
        _write(tmp, rel, content)
        files[rel] = {"sha256": _sha256_bytes(content), "class": cls}
    manifest = {
        "module": "development", "version": "0.1.0",
        "generated": "2026-08-06T00:00:00Z", "files": dict(sorted(files.items())),
    }
    _write(tmp, ".gigacode/manifest.json", json.dumps(manifest, ensure_ascii=False))
    # Copy the real doctor into the fixture so MODULE_ROOT resolves to the fixture.
    os.makedirs(os.path.join(tmp, "scripts"), exist_ok=True)
    shutil.copy(DOCTOR, os.path.join(tmp, "scripts", "gigacode_doctor.py"))
    return tmp


def test_healthy():
    fix = build_fixture()
    try:
        rc, out, err = run_doctor(fix)
        check("healthy exit 0", rc == 0, f"rc={rc} stdout={out} err={err}")
        check("healthy installation HEALTHY", out.strip().splitlines()[-2:] == [
            "installation: HEALTHY", "workflow: READY"], out)
        # gradlew warn fires (demo profile) but verdict B still passes
        check("gradlew warn present", "[warn] gradlew" in out, out)
        check("preflight skipped ok", "[ok] preflight" in out, out)
        # integrity.manifest absent -> warn (installation still HEALTHY)
        check("integrity warn present", "[warn] integrity.manifest" in out, out)
        # toolchain present on the dev machine -> no toolchain fail
        check("no toolchain fail", "[fail] toolchain" not in out, out)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_tampered_machine_file():
    fix = build_fixture()
    try:
        # Change VERSION content without updating the manifest -> sha mismatch.
        _write(fix, "VERSION", b"0.1.0-TAMPERED\n")
        rc, out, err = run_doctor(fix, "--json")
        check("tampered exit 1", rc == 1, f"rc={rc} stdout={out}")
        report = json.loads(out)
        check("tampered installation broken",
              report["installation"]["healthy"] is False, report)
        machine_fails = [c for c in report["installation"]["checks"]
                         if c["status"] == "fail" and "VERSION" in c["name"]]
        check("tampered names the file", len(machine_fails) == 1, machine_fails)
        check("tampered remediation mentions update",
              "update" in machine_fails[0]["remediation"], machine_fails[0])
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_missing_machine_file():
    fix = build_fixture()
    try:
        os.remove(os.path.join(fix, "VERSION"))
        rc, out, err = run_doctor(fix, "--json")
        check("missing-machine exit 1", rc == 1, f"rc={rc} stdout={out}")
        report = json.loads(out)
        check("missing-machine installation broken",
              report["installation"]["healthy"] is False, report)
        fails = [c for c in report["installation"]["checks"]
                 if c["status"] == "fail" and "VERSION" in c["name"]]
        check("missing-machine names the file", len(fails) == 1, fails)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_broken_json_config():
    fix = build_fixture()
    try:
        # Corrupt a JSON config (settings.json). A3 must report a json: fail.
        # (settings.json is machine-class, so A1 also flags the hash change;
        # the test asserts the json: check specifically.)
        _write(fix, ".gigacode/settings.json", b"{ not valid json")
        rc, out, err = run_doctor(fix, "--json")
        check("broken-json exit 1", rc == 1, f"rc={rc} stdout={out}")
        report = json.loads(out)
        json_fails = [c for c in report["installation"]["checks"]
                      if c["status"] == "fail" and c["name"].startswith("json:")
                      and "settings.json" in c["name"]]
        check("broken-json json check fires", len(json_fails) == 1, json_fails)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_missing_manifest():
    fix = build_fixture()
    try:
        os.remove(os.path.join(fix, ".gigacode", "manifest.json"))
        rc, out, err = run_doctor(fix)
        check("missing-manifest exit 2", rc == 2, f"rc={rc} stdout={out} err={err}")
        # --json path also exits 2 with a usable payload
        rc2, out2, err2 = run_doctor(fix, "--json")
        check("missing-manifest --json exit 2", rc2 == 2, f"rc={rc2} stdout={out2}")
        report = json.loads(out2)
        check("missing-manifest installation broken",
              report["installation"]["healthy"] is False, report)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_gradlew_warn_passes():
    """Demo-profile warn: gradlew present -> WARN, but verdict B still READY
    when preflight passes (skipped in tests)."""
    fix = build_fixture()
    try:
        rc, out, err = run_doctor(fix, "--json")
        check("gradlew-warn exit 0", rc == 0, f"rc={rc} stdout={out}")
        report = json.loads(out)
        check("gradlew-warn workflow ready", report["workflow"]["ready"] is True, report)
        gw = [c for c in report["workflow"]["checks"]
              if "gradlew" in c["name"] and c["status"] == "warn"]
        check("gradlew-warn check is warn", len(gw) == 1, gw)
        check("gradlew-warn preflight ok",
              any(c["name"].startswith("preflight") and c["status"] == "ok"
                  for c in report["workflow"]["checks"]), report)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_json_shape():
    fix = build_fixture()
    try:
        rc, out, err = run_doctor(fix, "--json")
        check("json-shape exit 0", rc == 0, f"rc={rc} stdout={out}")
        report = json.loads(out)
        check("json-shape top keys",
              set(report) == {"installation", "workflow", "version"}, set(report))
        check("json-shape version", report["version"] == "0.1.0", report["version"])
        inst = report["installation"]
        wf = report["workflow"]
        check("json-shape installation keys",
              set(inst) == {"healthy", "checks"}, set(inst))
        check("json-shape workflow keys", set(wf) == {"ready", "checks"}, set(wf))
        valid = {"ok", "warn", "fail"}
        for c in inst["checks"] + wf["checks"]:
            check("json-shape check keys",
                  set(c) == {"name", "status", "detail", "remediation"}, set(c))
            check("json-shape status valid", c["status"] in valid, c)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_version_fallback():
    """Source-template shape: root VERSION present, .gigacode/VERSION absent
    (the installer writes the latter to targets only, per Task 1 dual-write).
    The doctor must accept root VERSION as the version file (A4 ok, verdict A
    passes) — this is the path the live doctor against the source module takes.
    """
    fix = build_fixture()
    try:
        os.remove(os.path.join(fix, ".gigacode", "VERSION"))
        mpath = os.path.join(fix, ".gigacode", "manifest.json")
        with open(mpath, encoding="utf-8") as fh:
            manifest = json.load(fh)
        manifest["files"].pop(".gigacode/VERSION", None)
        with open(mpath, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
        rc, out, err = run_doctor(fix, "--json")
        check("version-fallback exit 0", rc == 0, f"rc={rc} stdout={out}")
        report = json.loads(out)
        check("version-fallback healthy", report["installation"]["healthy"] is True, report)
        hits = [c for c in report["installation"]["checks"]
                if c["name"].startswith("VERSION:") and c["status"] == "ok"]
        check("version-fallback VERSION ok", len(hits) == 1, hits)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_malformed_qg_section():
    """A non-dict lint section (e.g. "lint": "gradlew build") must produce a
    clean [fail] naming the key, never an AttributeError traceback
    (quality-gates.json is user-editable)."""
    fix = build_fixture()
    try:
        bad = dict(QG_DEMO)
        bad["lint"] = "gradlew build"
        _write(fix, ".gigacode/quality-gates.json",
               json.dumps(bad, ensure_ascii=False).encode("utf-8"))
        rc, out, err = run_doctor(fix, "--json")
        check("malformed-qg exit 1", rc == 1, f"rc={rc} stdout={out} err={err}")
        check("malformed-qg no traceback", "Traceback" not in (out + err), out + err)
        report = json.loads(out)
        check("malformed-qg workflow not ready",
              report["workflow"]["ready"] is False, report)
        hits = [c for c in report["workflow"]["checks"]
                if c["status"] == "fail" and "lint" in c["name"]]
        check("malformed-qg names lint", len(hits) >= 1, hits)
        check("malformed-qg schema remediation",
              all("структуру" in c["remediation"] for c in hits), hits)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_version_not_utf8():
    """A non-utf-8 VERSION must produce a clean [fail] (VERSION не читается),
    never a UnicodeDecodeError traceback (a machine file may be corrupted in
    place)."""
    fix = build_fixture()
    try:
        _write(fix, ".gigacode/VERSION", b"\xff\xfe\x80 bad bytes")
        rc, out, err = run_doctor(fix, "--json")
        check("version-nonutf8 exit 1", rc == 1, f"rc={rc} stdout={out} err={err}")
        check("version-nonutf8 no traceback",
              "Traceback" not in (out + err), out + err)
        report = json.loads(out)
        check("version-nonutf8 installation broken",
              report["installation"]["healthy"] is False, report)
        hits = [c for c in report["installation"]["checks"]
                if c["name"] == "VERSION" and c["status"] == "fail"
                and "не читается" in c["detail"]]
        check("version-nonutf8 fail named", len(hits) == 1, hits)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_toolchain_present():
    """On the dev machine python/node/git are on PATH -> toolchain checks ok."""
    fix = build_fixture()
    try:
        rc, out, err = run_doctor(fix, "--json")
        check("toolchain-present exit 0", rc == 0, f"rc={rc} stdout={out}")
        report = json.loads(out)
        for tool in ("python", "node", "git"):
            hits = [c for c in report["installation"]["checks"]
                    if c["name"].startswith(f"toolchain: {tool}")
                    and c["status"] == "ok"]
            check(f"toolchain-present {tool} ok", len(hits) == 1, hits)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_toolchain_missing():
    """Inject a stripped PATH (no python/node/git) via the subprocess env: the
    toolchain check must FAIL and the doctor must exit 1."""
    fix = build_fixture()
    try:
        stripped = {k: os.environ[k] for k in
                    ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATHEXT", "USERPROFILE")
                    if k in os.environ}
        stripped["PATH"] = fix  # the fixture dir contains no interpreters
        rc, out, err = run_doctor(fix, "--json", env=stripped)
        check("toolchain-missing exit 1", rc == 1, f"rc={rc} stdout={out}")
        report = json.loads(out)
        check("toolchain-missing installation broken",
              report["installation"]["healthy"] is False, report)
        for tool in ("python", "node", "git"):
            hits = [c for c in report["installation"]["checks"]
                    if c["name"].startswith(f"toolchain: {tool}")
                    and c["status"] == "fail"]
            check(f"toolchain-missing {tool} fail", len(hits) == 1, hits)
    finally:
        shutil.rmtree(fix, ignore_errors=True)


def test_malformed_qg_root():
    """A quality-gates.json whose JSON root is NOT an object (`[]`, `"x"`, 42)
    must produce a clean [fail] naming the root, never an AttributeError
    traceback (quality-gates.json is user-editable)."""
    for raw in (b"[]", b'"x"', b"42"):
        fix = build_fixture()
        try:
            lab = raw.decode()
            _write(fix, ".gigacode/quality-gates.json", raw)
            rc, out, err = run_doctor(fix, "--json")
            check(f"malformed-root[{lab}] exit 1", rc == 1,
                  f"raw={raw!r} rc={rc} stdout={out} err={err}")
            check(f"malformed-root[{lab}] no traceback",
                  "Traceback" not in (out + err), out + err)
            report = json.loads(out)
            check(f"malformed-root[{lab}] workflow not ready",
                  report["workflow"]["ready"] is False, report)
            hits = [c for c in report["workflow"]["checks"]
                    if c["status"] == "fail" and "корень" in c["name"]]
            check(f"malformed-root[{lab}] names root", len(hits) == 1, hits)
            check(f"malformed-root[{lab}] schema remediation",
                  all("структуру" in c["remediation"] for c in hits), hits)
        finally:
            shutil.rmtree(fix, ignore_errors=True)


def main():
    for fn in (test_healthy, test_tampered_machine_file, test_missing_machine_file,
               test_broken_json_config, test_missing_manifest, test_gradlew_warn_passes,
               test_json_shape, test_version_fallback, test_malformed_qg_section,
               test_version_not_utf8, test_toolchain_present, test_toolchain_missing,
               test_malformed_qg_root):
        fn()
    print(f"\nAll {PASSED} doctor checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
