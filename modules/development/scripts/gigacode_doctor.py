#!/usr/bin/env python3
"""GigaCode doctor (development module): read-only verifier for an installed
module's health (Verdict A) and workflow-readiness (Verdict B). Resolves its
module root as the parent of scripts/, so it runs correctly with any cwd (the
installer delegates with cwd=target).

Usage:
    python scripts/gigacode_doctor.py [--json] [--full]

Exit codes: 0 iff both verdicts pass (warns allowed); 1 on any fail; 2 on
usage error or missing/invalid manifest. Strictly read-only: writes no files;
the only subprocesses it launches are test_preflight --dry-run and, with
--full, the module smoke-check.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys

# UTF-8 stdio (Task 1 lesson): doctor output reaches pipes (installer
# delegation, host subshell) on hosts whose default codepage is not Cyrillic.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MODULE_ROOT = os.path.dirname(SCRIPT_DIR)
MANIFEST_PATH = os.path.join(MODULE_ROOT, ".gigacode", "manifest.json")
VERSION_PATH = os.path.join(MODULE_ROOT, ".gigacode", "VERSION")
MODULE_NAME = "development"

# JSON configs validated in-process (no json.tool subprocess): utf-8 json.loads.
JSON_CONFIGS = [
    ".gigacode/settings.json",
    ".gigacode/hooks/router.config.json",
    ".gigacode/quality-gates.json",
    ".gigacode/stages.json",
]
PREFLIGHT_REL = ".gigacode/hooks/gates/test_preflight.py"
PREFLIGHT_ARGS = ["--suite", "--all", "--dry-run"]
SKIP_PREFLIGHT_ENV = "GIGACODE_DOCTOR_SKIP_PREFLIGHT"
QG_SCHEMA_REM = ("исправьте структуру .gigacode/quality-gates.json "
                 "(схема: docs/quality-gates.md)")


def _sha256(path):
    # Line-ending-normalized hashing: \r\n -> \n so an installed machine file
    # hashes identically to the source manifest across checkouts with different
    # core.autocrlf (LF vs CRLF on disk must not fail the A1 check).
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk.replace(b"\r\n", b"\n"))
    return h.hexdigest()


def _read_text(path):
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def _load_json(path):
    return json.loads(_read_text(path))


def _abspath(rel):
    return os.path.join(MODULE_ROOT, *rel.split("/"))


def _root_posix():
    return MODULE_ROOT.replace(os.sep, "/")


def _check(name, status, detail="", remediation=""):
    return {"name": name, "status": status, "detail": detail, "remediation": remediation}


def _update_remediation():
    return (f"python scripts/gigacode_install.py update {MODULE_NAME} "
            f"\"{_root_posix()}\" (из монорепозитория)")


def _install_remediation():
    return (f"python scripts/gigacode_install.py install {MODULE_NAME} "
            f"\"{_root_posix()}\" (из монорепозитория)")


def _make_manifest_remediation():
    return (f"python scripts/gigacode_install.py make-manifest {MODULE_NAME} "
            "(из монорепозитория)")


def _which_any(names):
    for n in names:
        found = shutil.which(n)
        if found:
            return found
    return None


def _qg_section(qg, key):
    """Return (section, malformed). Absent/None → ({}, False) so callers keep
    the existing 'пустой' fail for missing sections; a present non-dict value
    → ({}, True) so the caller emits a clean structural fail (no traceback) for
    a user-editable quality-gates.json with the wrong shape."""
    sec = qg.get(key)
    if sec is None:
        return {}, False
    if isinstance(sec, dict):
        return sec, False
    return {}, True


def installation_checks(manifest):
    checks = []
    files = manifest.get("files", {})
    machine = [(r, e) for r, e in files.items() if e.get("class") == "machine"]
    user_merge = [(r, e) for r, e in files.items() if e.get("class") in ("user", "merge")]

    # A1: machine files present + sha256 match (mismatch/absence = FAIL)
    failures = []
    for rel, entry in machine:
        path = _abspath(rel)
        if not os.path.isfile(path):
            failures.append((rel, "отсутствует"))
        elif _sha256(path) != entry.get("sha256"):
            failures.append((rel, "sha256 не совпадает"))
    if failures:
        rem = _update_remediation()
        for rel, why in failures:
            checks.append(_check(f"machine: {rel}", "fail", why, rem))
    else:
        checks.append(_check("machine-файлы", "ok",
                             f"{len(machine)} файлов, хеши совпадают"))

    # A2: user/merge presence only (no hash) — absence is WARN (optional file)
    absent = [r for r, _ in user_merge if not os.path.exists(_abspath(r))]
    if absent:
        rem = _update_remediation()
        for rel in absent:
            checks.append(_check(f"presence: {rel}", "warn",
                                 "отсутствует (опционален)", rem))
    else:
        checks.append(_check("user/merge-файлы", "ok",
                             f"{len(user_merge)} файлов присутствуют"))

    # A3: JSON config validity (in-process json.loads, utf-8)
    for rel in JSON_CONFIGS:
        path = _abspath(rel)
        try:
            _load_json(path)
            checks.append(_check(f"json: {rel}", "ok", "валидный JSON"))
        except FileNotFoundError:
            checks.append(_check(f"json: {rel}", "fail", "файл отсутствует",
                                 _install_remediation()))
        except (json.JSONDecodeError, ValueError) as exc:
            checks.append(_check(f"json: {rel}", "fail", f"невалидный JSON: {exc}",
                                 f"python -m json.tool {rel}"))

    # A4: VERSION file readable. .gigacode/VERSION is the installed-target
    # marker (Task 1 dual-write: installer writes <target>/.gigacode/VERSION
    # from the source root VERSION); the source template ships only root
    # VERSION, so accept either path (installed targets have both). A present
    # but unreadable VERSION (non-utf-8 / locked) is a clean [fail], not a
    # traceback.
    ver, src, fail_msg = None, None, None
    try:
        ver = _read_text(VERSION_PATH).strip()
        src = ".gigacode/VERSION"
    except FileNotFoundError:
        try:
            ver = _read_text(os.path.join(MODULE_ROOT, "VERSION")).strip()
            src = "VERSION"
        except FileNotFoundError:
            fail_msg = "файлы VERSION отсутствуют"
        except (OSError, UnicodeDecodeError, ValueError):
            fail_msg = "VERSION не читается"
    except (OSError, UnicodeDecodeError, ValueError):
        fail_msg = "VERSION не читается"
    if ver is not None:
        checks.append(_check(f"VERSION: {src}", "ok", ver))
    else:
        checks.append(_check("VERSION", "fail", fail_msg, _install_remediation()))

    # A5: toolchain on PATH (shutil.which, no version subprocess)
    py = _which_any(("python3", "python", "py"))
    checks.append(_check("toolchain: python (3.x)", "ok" if py else "fail",
                         py or "не найден",
                         "" if py else "установите Python 3.x: https://python.org"))
    node = shutil.which("node")
    checks.append(_check("toolchain: node", "ok" if node else "fail",
                         node or "не найден",
                         "" if node else "установите Node.js: https://nodejs.org"))
    git = shutil.which("git")
    checks.append(_check("toolchain: git", "ok" if git else "fail",
                         git or "не найден",
                         "" if git else "установите git: https://git-scm.com"))
    openspec = shutil.which("openspec")
    checks.append(_check("toolchain: openspec (опционально)",
                         "ok" if openspec else "warn",
                         openspec or "не найден",
                         "" if openspec else "опциональный CLI; установите при необходимости"))
    serena = shutil.which("serena")
    checks.append(_check("toolchain: serena (опционально)",
                         "ok" if serena else "warn",
                         serena or "не найден",
                         "" if serena else "опциональный CLI; установите при необходимости"))

    # A6: integrity.manifest absent = WARN (baseline not generated)
    integrity_path = os.path.join(MODULE_ROOT, ".gigacode", "integrity.manifest")
    if os.path.isfile(integrity_path):
        checks.append(_check("integrity.manifest", "ok", "присутствует"))
    else:
        checks.append(_check("integrity.manifest", "warn",
                             "отсутствует (baseline не сгенерирован)",
                             "python .gigacode/hooks/integrity.py generate"))
    return checks


def _preflight_check():
    if os.environ.get(SKIP_PREFLIGHT_ENV) == "1":
        return _check("preflight: dry-run", "ok", "пропущен в тестах")
    script = _abspath(PREFLIGHT_REL)
    if not os.path.isfile(script):
        return _check("preflight: dry-run", "fail", "test_preflight.py отсутствует",
                      _update_remediation())
    proc = subprocess.run([sys.executable, script, *PREFLIGHT_ARGS],
                          cwd=MODULE_ROOT, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if proc.returncode == 0:
        return _check("preflight: dry-run", "ok", "exit 0")
    tail = (proc.stderr + proc.stdout).strip().splitlines()
    detail = "exit %s\n%s" % (proc.returncode,
                              "\n".join(tail[-5:]) if tail else "")
    return _check("preflight: dry-run", "fail", detail,
                  "исправьте конфигурацию тестов в .gigacode/quality-gates.json")


def _smoke_check_checks():
    if sys.platform == "win32":
        script = os.path.join(MODULE_ROOT, "scripts", "smoke-check.ps1")
        if not os.path.isfile(script):
            return [_check("smoke-check", "fail", "smoke-check.ps1 отсутствует",
                           _install_remediation())]
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
               "-File", script]
    else:
        script = os.path.join(MODULE_ROOT, "scripts", "smoke-check.sh")
        if not os.path.isfile(script):
            return [_check("smoke-check", "fail", "smoke-check.sh отсутствует",
                           _install_remediation())]
        cmd = ["bash", script]
    proc = subprocess.run(cmd, cwd=MODULE_ROOT, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if proc.returncode == 0:
        return [_check("smoke-check", "ok", "exit 0")]
    tail = (proc.stderr + proc.stdout).strip().splitlines()
    detail = "exit %s\n%s" % (proc.returncode,
                              "\n".join(tail[-5:]) if tail else "")
    return [_check("smoke-check", "fail", detail, "исправьте ошибки smoke-check")]


def workflow_checks(full):
    checks = []
    qg_path = _abspath(".gigacode/quality-gates.json")
    try:
        qg = _load_json(qg_path)
    except (FileNotFoundError, json.JSONDecodeError, ValueError) as exc:
        # A3 already reported the JSON failure; surface a B-side fail so the
        # verdict reflects that workflow config is unreadable.
        checks.append(_check("quality-gates: разбор", "fail",
                             "не читается: %s" % exc,
                             "исправьте .gigacode/quality-gates.json"))
        if full:
            checks.extend(_smoke_check_checks())
        return checks
    checks.append(_check("quality-gates: разбор", "ok", "валидный JSON"))

    # B0: quality-gates.json root must be an object (a user-editable file whose
    # JSON root parses to [] / "x" / 42 would otherwise traceback in the
    # section accesses below; emit a clean structural fail instead).
    if not isinstance(qg, dict):
        checks.append(_check("структура quality-gates.json: корень не объект",
                             "fail", "корень JSON не является объектом",
                             QG_SCHEMA_REM))
        if full:
            checks.extend(_smoke_check_checks())
        return checks

    # B1: non-empty lint.command, build.command, test.command
    test_sec, test_malformed = _qg_section(qg, "test")
    for field in ("lint", "build", "test"):
        sec, malformed = _qg_section(qg, field)
        if malformed:
            checks.append(_check(f"quality-gates: {field}", "fail",
                                 "секция не является объектом", QG_SCHEMA_REM))
            continue
        cmd = sec.get("command", "")
        checks.append(_check(f"quality-gates: {field}.command",
                             "ok" if cmd else "fail",
                             cmd or "пустой",
                             f"заполните {field}.command в .gigacode/quality-gates.json"))

    # B2: test.single_command contains {test_id}
    if test_malformed:
        checks.append(_check("quality-gates: test.single_command", "fail",
                             "секция test не является объектом", QG_SCHEMA_REM))
        single = ""
    else:
        single = test_sec.get("single_command", "")
        has_tid = "{test_id}" in single
        checks.append(_check("quality-gates: test.single_command",
                             "ok" if has_tid else "fail",
                             single or "пустой",
                             "добавьте {test_id} в test.single_command"))

    # B3: test_globs non-empty list
    globs = qg.get("test_globs", [])
    if isinstance(globs, list):
        checks.append(_check("quality-gates: test_globs",
                             "ok" if len(globs) > 0 else "fail",
                             f"{len(globs)} шаблонов",
                             "заполните test_globs списком в .gigacode/quality-gates.json"))
    else:
        checks.append(_check("quality-gates: test_globs", "fail",
                             "не список", QG_SCHEMA_REM))

    # B4: any command still containing ./gradlew = WARN (demo profile not replaced)
    all_commands = []
    for f in ("lint", "build", "test"):
        sec, malformed = _qg_section(qg, f)
        if not malformed:
            all_commands.append(sec.get("command", ""))
    all_commands.append(single)
    gradlew_hits = [c for c in all_commands if c and "./gradlew" in c]
    if gradlew_hits:
        checks.append(_check("gradlew: демонстрационный профиль", "warn",
                             "команды содержат ./gradlew",
                             "замените ./gradlew на вашу команду в .gigacode/quality-gates.json"))
    else:
        checks.append(_check("gradlew: демонстрационный профиль", "ok",
                             "команды не содержат ./gradlew"))

    # B5: test_preflight --suite --all --dry-run (skippable via env seam)
    checks.append(_preflight_check())

    if full:
        checks.extend(_smoke_check_checks())
    return checks


def _print_check(c):
    label = c["name"]
    status = c["status"]
    detail = c.get("detail", "")
    remediation = c.get("remediation", "")
    tag = {"ok": "[ok]", "warn": "[warn]", "fail": "[fail]"}[status]
    line = f"{tag} {label}"
    if detail:
        line += f" — {detail}"
    print(line)
    if remediation and status in ("warn", "fail"):
        print(f"  remediation: {remediation}")


def _emit(json_mode, inst, wf, version):
    healthy = not any(c["status"] == "fail" for c in inst)
    ready = not any(c["status"] == "fail" for c in wf)
    if json_mode:
        out = {
            "installation": {"healthy": healthy, "checks": inst},
            "workflow": {"ready": ready, "checks": wf},
            "version": version,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        for c in inst:
            _print_check(c)
        for c in wf:
            _print_check(c)
        print(f"installation: {'HEALTHY' if healthy else 'BROKEN'}")
        print(f"workflow: {'READY' if ready else 'NOT-READY'}")
    return 0 if (healthy and ready) else 1


def main(argv):
    full = False
    json_mode = False
    for a in argv[1:]:
        if a == "--full":
            full = True
        elif a == "--json":
            json_mode = True
        else:
            print(f"неизвестный аргумент: {a}", file=sys.stderr)
            print(__doc__.strip(), file=sys.stderr)
            return 2
    if not os.path.isfile(MANIFEST_PATH):
        rem = _install_remediation()
        inst = [_check("манифест установки", "fail",
                       "не найден: .gigacode/manifest.json", rem)]
        wf = [_check("workflow", "fail", "пропущен: манифест отсутствует", rem)]
        _emit(json_mode, inst, wf, "unknown")
        return 2
    try:
        manifest = _load_json(MANIFEST_PATH)
    except (json.JSONDecodeError, ValueError) as exc:
        rem = _make_manifest_remediation()
        inst = [_check("манифест установки", "fail", f"невалидный JSON: {exc}", rem)]
        wf = [_check("workflow", "fail", "пропущен: манифест невалиден", rem)]
        _emit(json_mode, inst, wf, "unknown")
        return 2
    version = manifest.get("version", "unknown")
    inst = installation_checks(manifest)
    wf = workflow_checks(full)
    return _emit(json_mode, inst, wf, version)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
