#!/usr/bin/env python3
"""GigaCode installer: VERSION + manifest + install/update lifecycle.

Replaces manual copies of modules/development and modules/analytics into target
projects. Walks the actual module file tree, classifies each file (machine /
user / merge) and produces a sha256 manifest; install/update consume that
manifest to drive idempotent copies with user-file preservation and a
no-duplicate .gitignore merge.

Usage:
    python scripts/gigacode_install.py make-manifest <module>
    python scripts/gigacode_install.py install <module> <target> [--yes]
    python scripts/gigacode_install.py update <module> <target> [--yes]
    python scripts/gigacode_install.py doctor <module> <target> [args...]

Source root is modules/<module>, overridable for hermetic tests via the
GIGACODE_INSTALL_SOURCE env var (test seam; not for users). Manifests live at
<source_root>/.gigacode/manifest.json (source) and
<target>/.gigacode/manifest.json (target). Mutating subcommands (install,
update) require interactive confirmation or --yes; non-interactive stdin without
--yes is refused.
"""
import datetime as _dt
import hashlib
import json
import os
import shutil
import subprocess
import sys

# Force UTF-8 stdout/stderr so Russian user-facing output survives redirection
# (pipes, subprocess capture) on hosts whose default codepage is not Cyrillic
# (e.g. Windows cp1252). Plain utf-8, strict errors (no "replace").
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# User-owned relpaths (forward-slash, relative to module root): installed only
# if absent, never overwritten on update.
USER_FILES = {
    ".gigacode/quality-gates.json",
    "rules/code-style.md",
    "rules/testing.md",
    "rules/git-safety.md",
    ".serena/project.yml",
    "AGENTS.md",
}
# Merge-class relpaths: append missing lines only, never duplicate.
MERGE_FILES = {".gitignore"}

# Manifest self-reference and runtime integrity baseline (always excluded).
SELF_MANIFEST = ".gigacode/manifest.json"
INTEGRITY_MANIFEST = ".gigacode/integrity.manifest"

# Runtime subtrees: exclude everything under these except the top-level .gitkeep.
RUNTIME_KEEP_GITKEEP_DIRS = (
    ".gigacode/approvals",
    "docs/development",
    "docs/features",
)
# Additional runtime subtrees under .gigacode (no .gitkeep keep).
GIGACODE_RUNTIME_PREFIXES = (
    ".gigacode/logs/",
    ".gigacode/tmp/",
)

# Directory names pruned during the walk (never descended into).
PRUNE_DIRS = {".git", "__pycache__", ".pytest_cache"}


def _utc_now_iso():
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _source_root(module, env=None):
    env = env or os.environ
    override = env.get("GIGACODE_INSTALL_SOURCE")
    if override:
        return override
    return os.path.join(REPO_ROOT, "modules", module)


def _read_version(source_root):
    path = os.path.join(source_root, "VERSION")
    if not os.path.isfile(path):
        raise SystemExit(f"VERSION file not found at {path}")
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read().strip()


def _sha256(path):
    # Line-ending-normalized hashing: \r\n -> \n so the manifest is portable
    # across checkouts with different core.autocrlf (a fresh clone hashes the
    # same file identically whether it lands LF or CRLF on disk).
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk.replace(b"\r\n", b"\n"))
    return h.hexdigest()


def _relpath(source_root, abspath):
    rel = os.path.relpath(abspath, source_root)
    return rel.replace(os.sep, "/")


def _is_excluded(relpath):
    # Manifest self-reference and integrity baseline.
    if relpath == SELF_MANIFEST or relpath == INTEGRITY_MANIFEST:
        return True
    parts = relpath.split("/")
    # Pruned dirs (also handled at walk time; this catches stray files).
    if any(p in PRUNE_DIRS for p in parts):
        return True
    # .pyc anywhere.
    if parts[-1].endswith(".pyc"):
        return True
    # graphify-out* dirs anywhere in the path.
    if any(p.startswith("graphify-out") for p in parts):
        return True
    # .gigacode runtime subtrees.
    if any(relpath.startswith(p) for p in GIGACODE_RUNTIME_PREFIXES):
        return True
    # Approval/dev-docs/feature-docs subtrees: keep only the top-level .gitkeep.
    for prefix in RUNTIME_KEEP_GITKEEP_DIRS:
        if relpath == prefix + "/.gitkeep":
            return False
        if relpath.startswith(prefix + "/"):
            return True
    return False


def _classify(relpath):
    if relpath in USER_FILES:
        return "user"
    if relpath in MERGE_FILES:
        return "merge"
    return "machine"


def _walk_source(source_root):
    """Yield (relpath, abspath) for each non-excluded file under source_root."""
    for dirpath, dirnames, filenames in os.walk(source_root):
        # Prune dirs in-place so os.walk does not descend.
        dirnames[:] = [
            d for d in dirnames
            if d not in PRUNE_DIRS and not d.startswith("graphify-out")
        ]
        for fn in filenames:
            abspath = os.path.join(dirpath, fn)
            rel = _relpath(source_root, abspath)
            if _is_excluded(rel):
                continue
            yield rel, abspath


def make_manifest(module):
    source_root = _source_root(module)
    if not os.path.isdir(source_root):
        raise SystemExit(f"source root not found: {source_root}")
    version = _read_version(source_root)
    files = {}
    for rel, abspath in _walk_source(source_root):
        files[rel] = {"sha256": _sha256(abspath), "class": _classify(rel)}
    manifest = {
        "module": module,
        "version": version,
        "generated": _utc_now_iso(),
        "files": dict(sorted(files.items())),
    }
    out_dir = os.path.join(source_root, ".gigacode")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "manifest.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"манифест записан: {out_path} ({len(files)} файлов)")
    return 0


def _load_manifest(path):
    if not os.path.isfile(path):
        raise SystemExit(f"манифест не найден: {path}")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (json.JSONDecodeError, ValueError) as exc:
        # Corrupt manifest -> clean house-style error (naming the file, advising
        # make-manifest) instead of a raw traceback.
        raise SystemExit(
            f"манифест невалиден JSON: {path}\n"
            "исправьте или регенерируйте его: "
            "python scripts/gigacode_install.py make-manifest <module>"
        )
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        raise SystemExit(
            f"манифест повреждён (нет корректного ключа 'files'): {path}\n"
            "регенерируйте его: "
            "python scripts/gigacode_install.py make-manifest <module>"
        )
    return manifest


def _confirm(action_desc, yes):
    if yes:
        return
    if not sys.stdin.isatty():
        raise SystemExit(
            f"отказ {action_desc}: stdin не интерактивный; передайте --yes "
            "для пропуска подтверждения"
        )
    sys.stdout.write(f"{action_desc}: Type yes to continue: ")
    sys.stdout.flush()
    line = sys.stdin.readline().strip()
    if line != "yes":
        raise SystemExit(f"прервано: подтверждение не получено (введено: {line!r})")


def _merge_gitignore(source_content, target_content):
    """Append source lines missing from target; no duplicates; preserve order."""
    source_lines = source_content.splitlines()
    target_lines = target_content.splitlines()
    existing = set(target_lines)
    appended = []
    for line in source_lines:
        if line not in existing:
            appended.append(line)
            existing.add(line)
    if not appended:
        return target_content
    merged = target_content
    if merged and not merged.endswith("\n"):
        merged += "\n"
    merged += "\n".join(appended) + "\n"
    return merged


def _copy_file(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)


def _stale_source_error(rel):
    """House-style error for a manifest-listed source file that has vanished."""
    raise SystemExit(
        f"файл источника отсутствует: {rel}\n"
        "манифест устарел; регенерируйте его: "
        "python scripts/gigacode_install.py make-manifest <module>"
    )


def _copy_source(src, dst, rel):
    """Copy a source file into target; a missing source becomes a house-style
    error (naming the file, advising make-manifest) instead of a raw
    FileNotFoundError traceback."""
    try:
        _copy_file(src, dst)
    except FileNotFoundError:
        _stale_source_error(rel)


def _install_file(source_root, target, rel, cls):
    """Place one file from source into target by class. Returns status string."""
    src = os.path.join(source_root, rel.replace("/", os.sep))
    dst = os.path.join(target, rel.replace("/", os.sep))
    try:
        if cls == "user":
            if os.path.exists(dst):
                return "user-kept"
            _copy_file(src, dst)
            return "user-new"
        if cls == "merge":
            with open(src, "r", encoding="utf-8") as fh:
                source_content = fh.read()
            if os.path.exists(dst):
                with open(dst, "r", encoding="utf-8") as fh:
                    target_content = fh.read()
                merged = _merge_gitignore(source_content, target_content)
                if merged != target_content:
                    with open(dst, "w", encoding="utf-8") as fh:
                        fh.write(merged)
                    return "merge"
                return "merge-unchanged"
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "w", encoding="utf-8") as fh:
                fh.write(_merge_gitignore(source_content, ""))
            return "merge"
        # machine
        _copy_file(src, dst)
        return "machine"
    except FileNotFoundError:
        _stale_source_error(rel)


def _write_target_meta(source_root, source_manifest, target):
    """Write <target>/.gigacode/VERSION and manifest.json (copy of source)."""
    gig_dir = os.path.join(target, ".gigacode")
    os.makedirs(gig_dir, exist_ok=True)
    version_path = os.path.join(source_root, "VERSION")
    with open(version_path, "r", encoding="utf-8") as fh:
        version_content = fh.read()
    if not version_content.endswith("\n"):
        version_content += "\n"
    with open(os.path.join(gig_dir, "VERSION"), "w", encoding="utf-8") as fh:
        fh.write(version_content)
    with open(os.path.join(gig_dir, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(source_manifest, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


POSTINSTALL_CHECKLIST = """\
Установка завершена. Дальнейшие шаги:
  1. Настройте .gigacode/quality-gates.json: test.command, test.single_command,
     test_globs; для монорепо — reactor.
  2. Замените примеры правил в rules/code-style.md и rules/testing.md.
  3. Укажите защищённые ветки в rules/git-safety.md.
  4. Сгенерируйте baseline: python .gigacode/hooks/integrity.py generate
"""


def _run_smoke_check(target):
    """Run target's smoke-check; failure is a WARNING, not an install failure."""
    if sys.platform == "win32":
        script = os.path.join(target, "scripts", "smoke-check.ps1")
        if not os.path.isfile(script):
            print("ВНИМАНИЕ: smoke-check отсутствует (scripts/smoke-check.ps1); пропуск.")
            return
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script]
    else:
        script = os.path.join(target, "scripts", "smoke-check.sh")
        if not os.path.isfile(script):
            print("ВНИМАНИЕ: smoke-check отсутствует (scripts/smoke-check.sh); пропуск.")
            return
        cmd = ["bash", script]
    proc = subprocess.run(cmd, cwd=target)
    if proc.returncode != 0:
        print(
            f"ВНИМАНИЕ: smoke-check завершился с кодом {proc.returncode}; "
            "установка всё равно завершена."
        )


def install(module, target, yes):
    source_root = _source_root(module)
    target_manifest = os.path.join(target, ".gigacode", "manifest.json")
    if os.path.isfile(target_manifest):
        print(
            f"отказ: целевой манифест уже существует ({target_manifest}); "
            "используйте 'update' для обновления.",
            file=sys.stderr,
        )
        return 1
    _confirm("install", yes)
    os.makedirs(target, exist_ok=True)
    source_manifest_path = os.path.join(source_root, ".gigacode", "manifest.json")
    source_manifest = _load_manifest(source_manifest_path)
    counts = {
        "machine": 0, "user-new": 0, "user-kept": 0,
        "merge": 0, "merge-unchanged": 0,
    }
    for rel, entry in source_manifest["files"].items():
        result = _install_file(source_root, target, rel, entry["class"])
        counts[result] = counts.get(result, 0) + 1
    _write_target_meta(source_root, source_manifest, target)
    print(
        "установлено: machine={machine}, user-new={user-new}, "
        "user-kept={user-kept}, merge={merge}".format(**counts)
    )
    print(POSTINSTALL_CHECKLIST)
    _run_smoke_check(target)
    return 0


def _run_doctor(target, pass_args):
    """Run <target>/scripts/gigacode_doctor.py; tolerate absence with a note."""
    doctor = os.path.join(target, "scripts", "gigacode_doctor.py")
    if not os.path.isfile(doctor):
        print(
            f"замечание: scripts/gigacode_doctor.py не найден в {target}; "
            "doctor пропущен (построен в более поздней задаче)."
        )
        return None
    cmd = [sys.executable, doctor, *pass_args]
    proc = subprocess.run(cmd, cwd=target)
    return proc.returncode


def update(module, target, yes):
    source_root = _source_root(module)
    target_manifest = os.path.join(target, ".gigacode", "manifest.json")
    if not os.path.isfile(target_manifest):
        print(
            f"отказ: целевой манифест не найден ({target_manifest}); "
            "используйте 'install' для первичной установки.",
            file=sys.stderr,
        )
        return 1
    _confirm("update", yes)
    source_manifest_path = os.path.join(source_root, ".gigacode", "manifest.json")
    new_manifest = _load_manifest(source_manifest_path)
    old_manifest = _load_manifest(target_manifest)
    old_files = old_manifest.get("files", {})
    new_files = new_manifest.get("files", {})
    backup_dir = os.path.join(target, ".gigacode", "tmp", "update-backups")

    added = []
    updated = []
    backed_up = []
    user_kept = 0
    user_new = []
    removed = []

    for rel, entry in new_files.items():
        cls = entry["class"]
        new_sha = entry["sha256"]
        old_entry = old_files.get(rel)
        if cls == "user":
            dst = os.path.join(target, rel.replace("/", os.sep))
            if os.path.exists(dst):
                user_kept += 1
            else:
                src = os.path.join(source_root, rel.replace("/", os.sep))
                _copy_source(src, dst, rel)
                user_new.append(rel)
            continue
        if cls == "merge":
            _install_file(source_root, target, rel, "merge")
            continue
        # machine
        src = os.path.join(source_root, rel.replace("/", os.sep))
        dst = os.path.join(target, rel.replace("/", os.sep))
        if old_entry is None:
            _copy_source(src, dst, rel)
            added.append(rel)
            continue
        old_sha = old_entry.get("sha256")
        current_sha = _sha256(dst) if os.path.isfile(dst) else None
        if current_sha is not None and current_sha != old_sha:
            # locally modified -> back up before overwriting
            backup_path = os.path.join(backup_dir, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(backup_path), exist_ok=True)
            shutil.copy2(dst, backup_path)
            backed_up.append(rel)
        _copy_source(src, dst, rel)
        if new_sha != old_sha:
            updated.append(rel)
    for rel in old_files:
        if rel not in new_files:
            removed.append(rel)
    _write_target_meta(source_root, new_manifest, target)
    print("обновление завершено:")
    print(f"  добавлено (machine): {len(added)} {added if added else ''}")
    print(f"  обновлено (machine): {len(updated)} {updated if updated else ''}")
    print(
        f"  резервные копии (локально изменённые): "
        f"{len(backed_up)} {backed_up if backed_up else ''}"
    )
    print(
        f"  пользовательские файлы сохранены: {user_kept}; "
        f"новых: {len(user_new)} {user_new if user_new else ''}"
    )
    print(
        f"  удалено из манифеста (НЕ удалены с диска): "
        f"{len(removed)} {removed if removed else ''}"
    )
    doctor_rc = _run_doctor(target, [])
    if doctor_rc is not None and doctor_rc != 0:
        print(f"ВНИМАНИЕ: doctor завершился с кодом {doctor_rc}.")
    print("напоминание: python .gigacode/hooks/integrity.py generate")
    return 0


def doctor(module, target, pass_args):
    # module is accepted for naming symmetry; doctor operates on the target.
    target = os.path.abspath(target)
    doctor = os.path.join(target, "scripts", "gigacode_doctor.py")
    if not os.path.isfile(doctor):
        print(f"ошибка: scripts/gigacode_doctor.py не найден в {target}.", file=sys.stderr)
        return 1
    cmd = [sys.executable, doctor, *pass_args]
    proc = subprocess.run(cmd, cwd=target)
    return proc.returncode


def _parse_flags(rest):
    """Split rest into (positional, yes). Only --yes is recognized."""
    yes = False
    positional = []
    for a in rest:
        if a == "--yes":
            yes = True
        else:
            positional.append(a)
    return positional, yes


def main(argv):
    if len(argv) < 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    cmd = argv[1]

    if cmd == "doctor":
        # doctor forwards ALL args after <target> to the target doctor script
        # (including --yes/--json/etc.); _parse_flags would strip --yes, so
        # bypass it and pass the raw remainder through.
        if len(argv) < 4:
            print("usage: doctor <module> <target> [args...]", file=sys.stderr)
            return 2
        return doctor(argv[2], argv[3], argv[4:])

    positional, yes = _parse_flags(argv[2:])

    if cmd == "make-manifest":
        if len(positional) != 1:
            print("usage: make-manifest <module>", file=sys.stderr)
            return 2
        return make_manifest(positional[0])
    if cmd == "install":
        if len(positional) != 2:
            print("usage: install <module> <target> [--yes]", file=sys.stderr)
            return 2
        return install(positional[0], positional[1], yes)
    if cmd == "update":
        if len(positional) != 2:
            print("usage: update <module> <target> [--yes]", file=sys.stderr)
            return 2
        return update(positional[0], positional[1], yes)
    print(f"неизвестная команда: {cmd}", file=sys.stderr)
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
