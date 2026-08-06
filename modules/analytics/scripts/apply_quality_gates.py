#!/usr/bin/env python3
"""Human applies the machine's proposed quality-gates profile (analytics).

Reads quality-gates.proposed.json from the project root (created by the
/flow-v3-setup-gates command), validates it against the analytics schema
(final_validators[] + openspec_validate), prints a unified diff against the
current .gigacode/quality-gates.json, backs up and applies it. Requires an
explicit --confirm (the agent cannot satisfy this alone — the lifecycle tools
are blocked for the agent by git_guard).

Usage:
    python scripts/apply_quality_gates.py --confirm

Exit codes: 0 applied; 1 absent/invalid (nothing written); 2 missing --confirm.
"""
import difflib
import json
import os
import shutil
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
    fv = proposed.get("final_validators")
    if not isinstance(fv, list):
        problems.append("final_validators: должен быть списком")
    else:
        for i, v in enumerate(fv):
            if not isinstance(v, dict):
                problems.append(f"final_validators[{i}]: запись не объект")
                continue
            if not (isinstance(v.get("name"), str) and v.get("name")):
                problems.append(f"final_validators[{i}]: поле name должно быть "
                                "непустой строкой")
            if not isinstance(v.get("command"), str):
                problems.append(f"final_validators[{i}]: поле command должно "
                                "быть строкой (может быть пустой)")
            if not isinstance(v.get("applies_to"), list):
                problems.append(f"final_validators[{i}]: поле applies_to должно "
                                "быть списком")
    osc = proposed.get("openspec_validate")
    if not isinstance(osc, dict):
        problems.append("openspec_validate: секция не является объектом")
    else:
        cmd = osc.get("command")
        if not (isinstance(cmd, str) and cmd.strip()):
            problems.append("openspec_validate.command: команда не задана "
                            "(пустая)")
    return problems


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
        print("схема профиля: docs/quality-gates.md", file=sys.stderr)
        return 1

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
    if os.path.isfile(qg_path):
        shutil.copy2(qg_path, backup_path)
    with open(qg_path, "w", encoding="utf-8") as fh:
        fh.write(proposed_text)

    print(f"профиль применён: final_validators/openspec_validate записаны в "
          f"{QG_REL}")
    print("напоминание: python .gigacode/hooks/integrity.py generate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
