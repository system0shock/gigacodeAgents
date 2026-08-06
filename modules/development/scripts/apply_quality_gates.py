#!/usr/bin/env python3
"""Human applies the machine's proposed quality-gates profile (development).

Reads quality-gates.proposed.json from the project root (created by the
/flow-v3-setup-gates command), validates it against the module's schema,
prints a unified diff against the current .gigacode/quality-gates.json, backs
up and applies it. Requires an explicit --confirm (the agent cannot satisfy
this alone — the lifecycle tools are blocked for the agent by git_guard).
On the development module it also re-runs the test preflight dry-run and rolls
the applied file back on failure.

Usage:
    python scripts/apply_quality_gates.py --confirm

Exit codes: 0 applied; 1 absent/invalid/preflight failure (nothing written or
rolled back); 2 missing --confirm.
"""
import difflib
import json
import os
import shutil
import subprocess
import sys

# UTF-8 stdio (Task 1 lesson): output reaches pipes (host subshell, `!{}`
# command injection) on hosts whose default codepage is not Cyrillic.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
QG_REL = ".gigacode/quality-gates.json"
PROPOSED_REL = "quality-gates.proposed.json"
BACKUP_REL = ".gigacode/tmp/quality-gates.backup.json"
PREFLIGHT_REL = ".gigacode/hooks/gates/test_preflight.py"
PREFLIGHT_ARGS = ["--suite", "--all", "--dry-run"]
SKIP_PREFLIGHT_ENV = "GIGACODE_APPLY_SKIP_PREFLIGHT"


def _root():
    """Project root: parent of scripts/, honoring GIGACODE_ROOT (test seam)."""
    override = os.environ.get("GIGACODE_ROOT")
    if override:
        return override
    return os.path.dirname(SCRIPT_DIR)


def _abspath(rel):
    return os.path.join(_root(), *rel.split("/"))


def _read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _validate(proposed):
    """Return a list of Russian problem strings (empty == structure valid)."""
    problems = []
    if not isinstance(proposed, dict):
        return ["корень proposed-файла не объект"]
    for sect in ("lint", "build", "test"):
        sec = proposed.get(sect)
        if not isinstance(sec, dict):
            problems.append(f"{sect}: секция не является объектом")
            continue
        cmd = sec.get("command")
        if not (isinstance(cmd, str) and cmd.strip()):
            problems.append(f"{sect}.command: команда не задана (пустая)")
    test = proposed.get("test")
    single = test.get("single_command") if isinstance(test, dict) else None
    if not (isinstance(single, str) and "{test_id}" in single):
        problems.append("test.single_command: не содержит плейсхолдер {test_id}")
    globs = proposed.get("test_globs")
    if not (isinstance(globs, list) and globs
            and all(isinstance(g, str) for g in globs)):
        problems.append("test_globs: должен быть непустым списком строк")
    clean_code = proposed.get("clean_code")
    if clean_code is not None and not isinstance(clean_code, dict):
        problems.append("clean_code: должен быть объектом (словарём)")
    return problems


def _preflight():
    """Run the test preflight dry-run; return (ok, stderr_tail)."""
    if os.environ.get(SKIP_PREFLIGHT_ENV) == "1":
        return True, ""
    env = dict(os.environ)
    env["GIGACODE_ROOT"] = _root()
    proc = subprocess.run(
        [sys.executable, _abspath(PREFLIGHT_REL), *PREFLIGHT_ARGS],
        cwd=_root(), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace")
    if proc.returncode == 0:
        return True, ""
    tail = (proc.stderr + proc.stdout).strip().splitlines()
    return False, "\n".join(tail[-5:]) if tail else "(нет вывода)"


def main(argv):
    if "--confirm" not in argv[1:]:
        print("отказ: требуется явный флаг --confirm", file=sys.stderr)
        print("usage: python scripts/apply_quality_gates.py --confirm",
              file=sys.stderr)
        return 2

    proposed_path = _abspath(PROPOSED_REL)
    if not os.path.isfile(proposed_path):
        print(f"ошибка: не найден подготовленный профиль: {PROPOSED_REL}",
              file=sys.stderr)
        print("сначала выполните команду /flow-v3-setup-gates, чтобы создать "
              "черновик профиля", file=sys.stderr)
        return 1
    try:
        proposed = _read_json(proposed_path)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"ошибка: {PROPOSED_REL} невалиден: {exc}", file=sys.stderr)
        return 1

    problems = _validate(proposed)
    if problems:
        print(f"ошибка: {PROPOSED_REL} не прошёл проверку структуры:",
              file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1

    if "clean_code" not in proposed:
        print("замечание: clean_code отсутствует в профиле; gate_clean_code "
              "будет использовать дефолтные пороги.")

    qg_path = _abspath(QG_REL)
    current_text = ""
    if os.path.isfile(qg_path):
        with open(qg_path, "r", encoding="utf-8") as fh:
            current_text = fh.read()
    proposed_text = json.dumps(proposed, ensure_ascii=False, indent=2) + "\n"

    print("--- diff (текущий .gigacode/quality-gates.json -> предложенный) ---")
    for line in difflib.unified_diff(
            current_text.splitlines(), proposed_text.splitlines(),
            fromfile="current", tofile="proposed", lineterm=""):
        print(line)
    print("--- конец diff ---")

    backup_path = _abspath(BACKUP_REL)
    os.makedirs(os.path.dirname(backup_path), exist_ok=True)
    had_previous = os.path.isfile(qg_path)
    if had_previous:
        shutil.copy2(qg_path, backup_path)
    with open(qg_path, "w", encoding="utf-8") as fh:
        fh.write(proposed_text)

    ok, tail = _preflight()
    if not ok:
        if had_previous:
            shutil.copy2(backup_path, qg_path)
            print("ошибка: предварительная проверка тестов (preflight) провалилась; "
                  "применение отменено, предыдущий профиль восстановлен.",
                  file=sys.stderr)
        else:
            # No previous profile: no backup was written, so "restore" means
            # deleting the file this run just created (copy2 of a nonexistent
            # backup would raise FileNotFoundError and leave it applied).
            if os.path.isfile(qg_path):
                os.remove(qg_path)
            print("ошибка: предварительная проверка тестов (preflight) провалилась; "
                  "применение отменено (профиль ранее отсутствовал, созданный файл "
                  "удалён).", file=sys.stderr)
        print(tail, file=sys.stderr)
        return 1

    print("профиль применён: lint/build/test/test_globs/clean_code записаны в "
          f"{QG_REL}")
    print("напоминание: python .gigacode/hooks/integrity.py generate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
