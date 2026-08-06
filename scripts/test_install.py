#!/usr/bin/env python3
"""Hermetic tests for scripts/gigacode_install.py. Run from the repo root:
    python scripts/test_install.py

Builds a minimal fake module fixture in a temp dir, points the installer at it
via the GIGACODE_INSTALL_SOURCE env var (test seam), and exercises
make-manifest / install / update. The real modules/development and
modules/analytics trees are never touched.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

# Force UTF-8 stdio so the suite is robust regardless of host locale (Windows
# cp1251/cp1252 included); failure messages may quote Russian installer output.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLER = os.path.join(REPO_ROOT, "scripts", "gigacode_install.py")
PASSED = 0


def check(name, condition, detail=""):
    # explicit raise (not assert) so python -O cannot neuter the suite
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


def run_installer(args, env=None, cwd=None, stdin=None):
    env = dict(env) if env else {}
    full_env = dict(os.environ)
    full_env.update(env)
    proc = subprocess.run(
        [sys.executable, INSTALLER, *args],
        cwd=cwd or REPO_ROOT,
        env=full_env,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.returncode, proc.stdout, proc.stderr


def build_fixture():
    """Temp fake module root: machine files, user files, .gitignore, decoys."""
    tmp = tempfile.mkdtemp(prefix="gigacode-install-test-")
    files = {
        "VERSION": "0.1.0\n",
        "README.md": "fake module readme\n",
        "STALE.md": "this will disappear in the update scenario\n",
        ".gitignore": "__pycache__/\n*.pyc\n.gigacode/logs/\n",
        "AGENTS.md": "user-editable agents file\n",
        ".serena/project.yml": "project_name: fake\n",
        ".gigacode/quality-gates.json": "{}\n",
        ".gigacode/settings.json": "{}\n",
        ".gigacode/hooks/x.py": "# fake hook\n",
        ".gigacode/approvals/.gitkeep": "",
        ".gigacode/logs/junk.jsonl": '{"event":"decoy"}\n',
        "rules/code-style.md": "sample code style\n",
        "rules/testing.md": "sample testing\n",
        "rules/git-safety.md": "sample git safety\n",
        "docs/development/.gitkeep": "",
        "docs/features/.gitkeep": "",
        "__pycache__/x.pyc": "<decoy pyc>",
    }
    for rel, content in files.items():
        path = os.path.join(tmp, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
    return tmp


def test_make_manifest(fixture):
    env = {"GIGACODE_INSTALL_SOURCE": fixture}
    rc, out, err = run_installer(["make-manifest", "dev-fixture"], env=env)
    check("make-manifest exit", rc == 0, f"rc={rc} stdout={out} err={err}")
    manifest_path = os.path.join(fixture, ".gigacode", "manifest.json")
    check("manifest written", os.path.isfile(manifest_path))
    with open(manifest_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    check("manifest module field", manifest["module"] == "dev-fixture")
    check("manifest version field", manifest["version"] == "0.1.0")
    check("manifest generated field", "generated" in manifest)
    files = manifest["files"]

    check("relpaths forward-slash", "\\" not in "".join(files), str(list(files)))

    check("VERSION machine", files.get("VERSION", {}).get("class") == "machine")
    check("README.md machine", files.get("README.md", {}).get("class") == "machine")
    check("STALE.md machine", files.get("STALE.md", {}).get("class") == "machine")
    check(".gitignore merge", files.get(".gitignore", {}).get("class") == "merge")
    check("AGENTS.md user", files.get("AGENTS.md", {}).get("class") == "user")
    check(".serena/project.yml user", files.get(".serena/project.yml", {}).get("class") == "user")
    check(".gigacode/quality-gates.json user", files.get(".gigacode/quality-gates.json", {}).get("class") == "user")
    check("rules/code-style.md user", files.get("rules/code-style.md", {}).get("class") == "user")
    check("rules/testing.md user", files.get("rules/testing.md", {}).get("class") == "user")
    check("rules/git-safety.md user", files.get("rules/git-safety.md", {}).get("class") == "user")
    check(".gigacode/settings.json machine", files.get(".gigacode/settings.json", {}).get("class") == "machine")
    check(".gigacode/hooks/x.py machine", files.get(".gigacode/hooks/x.py", {}).get("class") == "machine")
    check("sha256 present for VERSION", len(files.get("VERSION", {}).get("sha256", "")) == 64)

    check("logs/junk.jsonl excluded", ".gigacode/logs/junk.jsonl" not in files)
    check("__pycache__/x.pyc excluded", "__pycache__/x.pyc" not in files)
    check("manifest self excluded", ".gigacode/manifest.json" not in files)
    check("integrity.manifest excluded (absent)", ".gigacode/integrity.manifest" not in files)

    check(".gigacode/approvals/.gitkeep kept", ".gigacode/approvals/.gitkeep" in files)
    check("docs/development/.gitkeep kept", "docs/development/.gitkeep" in files)
    check("docs/features/.gitkeep kept", "docs/features/.gitkeep" in files)
    check(".gigacode/approvals/.gitkeep machine", files.get(".gigacode/approvals/.gitkeep", {}).get("class") == "machine")
    return manifest


def test_install_empty(fixture):
    env = {"GIGACODE_INSTALL_SOURCE": fixture}
    target = tempfile.mkdtemp(prefix="gigacode-install-target-")
    try:
        shutil.rmtree(target)
        os.makedirs(target)
        rc, out, err = run_installer(
            ["install", "dev-fixture", target, "--yes"], env=env
        )
        check("install exit", rc == 0, f"rc={rc} stdout={out} err={err}")

        check("target VERSION present", os.path.isfile(os.path.join(target, "VERSION")))
        check("target README.md present", os.path.isfile(os.path.join(target, "README.md")))
        check("target STALE.md present", os.path.isfile(os.path.join(target, "STALE.md")))
        check("target .gigacode/settings.json present", os.path.isfile(os.path.join(target, ".gigacode", "settings.json")))
        check("target .gigacode/hooks/x.py present", os.path.isfile(os.path.join(target, ".gigacode", "hooks", "x.py")))

        check("target AGENTS.md created", os.path.isfile(os.path.join(target, "AGENTS.md")))
        check("target rules/code-style.md created", os.path.isfile(os.path.join(target, "rules", "code-style.md")))
        check("target .serena/project.yml created", os.path.isfile(os.path.join(target, ".serena", "project.yml")))
        check("target .gigacode/quality-gates.json created", os.path.isfile(os.path.join(target, ".gigacode", "quality-gates.json")))

        check("target .gigacode/VERSION written", os.path.isfile(os.path.join(target, ".gigacode", "VERSION")))
        with open(os.path.join(target, ".gigacode", "VERSION"), "r", encoding="utf-8") as fh:
            check("target .gigacode/VERSION == 0.1.0", fh.read().strip() == "0.1.0")
        check("target .gigacode/manifest.json written", os.path.isfile(os.path.join(target, ".gigacode", "manifest.json")))

        check("decoy logs not copied", not os.path.exists(os.path.join(target, ".gigacode", "logs", "junk.jsonl")))
        check("decoy __pycache__ not copied", not os.path.exists(os.path.join(target, "__pycache__", "x.pyc")))

        gi_path = os.path.join(target, ".gitignore")
        check("target .gitignore written", os.path.isfile(gi_path))
        with open(gi_path, "r", encoding="utf-8") as fh:
            gi_content = fh.read()
        check(
            ".gitignore has all source lines",
            "__pycache__/" in gi_content and "*.pyc" in gi_content and ".gigacode/logs/" in gi_content,
            gi_content,
        )

        return target
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise


def test_install_refuses_over_manifest(fixture, target):
    env = {"GIGACODE_INSTALL_SOURCE": fixture}
    rc, out, err = run_installer(
        ["install", "dev-fixture", target, "--yes"], env=env
    )
    check("install refuses over manifest", rc != 0, f"rc={rc} err={err}")
    combined = (out + " " + err).lower()
    check("refusal points to update", "update" in combined, combined)


def test_second_install_preserves_user_file(fixture, target):
    env = {"GIGACODE_INSTALL_SOURCE": fixture}
    user_file = os.path.join(target, "rules", "code-style.md")
    with open(user_file, "w", encoding="utf-8") as fh:
        fh.write("USER EDITED CONTENT\n")
    # Remove the target manifest so install is allowed again (only the manifest
    # gate triggers; non-empty target dir is fine per the ambiguity resolution).
    os.remove(os.path.join(target, ".gigacode", "manifest.json"))
    rc, out, err = run_installer(
        ["install", "dev-fixture", target, "--yes"], env=env
    )
    check("second install exit", rc == 0, f"rc={rc} err={err}")
    with open(user_file, "r", encoding="utf-8") as fh:
        check("user file preserved on re-install", fh.read() == "USER EDITED CONTENT\n")


def test_gitignore_idempotent(target):
    gi_path = os.path.join(target, ".gitignore")
    with open(gi_path, "r", encoding="utf-8") as fh:
        gi_after = fh.read()
    lines_after = gi_after.splitlines()
    check(
        ".gitignore no duplicate lines",
        len(lines_after) == len(set(lines_after)),
        gi_after,
    )
    for line in ("__pycache__/", "*.pyc", ".gigacode/logs/"):
        check(f".gitignore {line!r} exactly once", lines_after.count(line) == 1, gi_after)


def test_update(fixture, target):
    env = {"GIGACODE_INSTALL_SOURCE": fixture}

    # Locally modify a machine file in the target (sha will diverge from old manifest).
    readme_target = os.path.join(target, "README.md")
    with open(readme_target, "w", encoding="utf-8") as fh:
        fh.write("LOCALLY MODIFIED README\n")

    # Bump VERSION, change README source content, remove STALE.md from the source.
    with open(os.path.join(fixture, "VERSION"), "w", encoding="utf-8") as fh:
        fh.write("0.2.0\n")
    with open(os.path.join(fixture, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("new readme content from source\n")
    os.remove(os.path.join(fixture, "STALE.md"))

    # Regenerate source manifest.
    rc, out, err = run_installer(["make-manifest", "dev-fixture"], env=env)
    check("make-manifest (update) exit", rc == 0, f"rc={rc} err={err}")
    manifest_path = os.path.join(fixture, ".gigacode", "manifest.json")
    with open(manifest_path, "r", encoding="utf-8") as fh:
        new_manifest = json.load(fh)
    check("new manifest version 0.2.0", new_manifest["version"] == "0.2.0")
    check("STALE.md removed from new manifest", "STALE.md" not in new_manifest["files"])

    # Run update.
    rc, out, err = run_installer(
        ["update", "dev-fixture", target, "--yes"], env=env
    )
    check("update exit", rc == 0, f"rc={rc} stdout={out} err={err}")

    with open(readme_target, "r", encoding="utf-8") as fh:
        check("machine README overwritten", fh.read() == "new readme content from source\n")

    user_file = os.path.join(target, "rules", "code-style.md")
    with open(user_file, "r", encoding="utf-8") as fh:
        check("user file kept on update", fh.read() == "USER EDITED CONTENT\n")

    backup_path = os.path.join(target, ".gigacode", "tmp", "update-backups", "README.md")
    check("backup created", os.path.isfile(backup_path))
    with open(backup_path, "r", encoding="utf-8") as fh:
        check("backup content is local modification", fh.read() == "LOCALLY MODIFIED README\n")
    out_lower = out.lower()
    check(
        "backup reported",
        ("резерв" in out_lower or "backup" in out_lower) and "README.md" in out,
        out,
    )
    check("removal reported", "STALE.md" in out, out)

    with open(os.path.join(target, ".gigacode", "VERSION"), "r", encoding="utf-8") as fh:
        check("target .gigacode/VERSION bumped", fh.read().strip() == "0.2.0")
    with open(os.path.join(target, "VERSION"), "r", encoding="utf-8") as fh:
        check("target root VERSION bumped", fh.read().strip() == "0.2.0")

    # Removed file is NOT deleted from disk (report-only).
    check("STALE.md not deleted from disk", os.path.isfile(os.path.join(target, "STALE.md")))

    # Doctor delegation tolerates absence (fixture ships no gigacode_doctor.py).
    check(
        "doctor absence noted",
        "gigacode_doctor.py" in out and ("пропущен" in out_lower or "skip" in out_lower),
        out,
    )


def test_confirmation_gate(fixture):
    """install without --yes on non-interactive stdin must refuse."""
    env = {"GIGACODE_INSTALL_SOURCE": fixture}
    target = tempfile.mkdtemp(prefix="gigacode-install-confirm-")
    try:
        shutil.rmtree(target)
        os.makedirs(target)
        # subprocess with closed stdin (no input, not a tty) => must refuse.
        rc, out, err = run_installer(
            ["install", "dev-fixture", target], env=env, stdin=""
        )
        check("install without --yes refused", rc != 0, f"rc={rc} err={err}")
    finally:
        shutil.rmtree(target, ignore_errors=True)


def test_doctor_passthrough(fixture):
    """doctor forwards ALL extra args (incl. --yes/--json) to the target script."""
    env = {"GIGACODE_INSTALL_SOURCE": fixture}
    target = tempfile.mkdtemp(prefix="gigacode-doctor-")
    try:
        doctor_script = os.path.join(target, "scripts", "gigacode_doctor.py")
        os.makedirs(os.path.dirname(doctor_script), exist_ok=True)
        with open(doctor_script, "w", encoding="utf-8") as fh:
            fh.write("import sys\nprint('ARGS ' + ' '.join(sys.argv[1:]))\n")
        rc, out, err = run_installer(
            ["doctor", "dev-fixture", target, "--yes", "--json", "--fix"],
            env=env,
        )
        check("doctor exit", rc == 0, f"rc={rc} stdout={out} err={err}")
        check("doctor forwards --yes", "--yes" in out, out)
        check("doctor forwards --json", "--json" in out, out)
        check("doctor forwards --fix", "--fix" in out, out)
    finally:
        shutil.rmtree(target, ignore_errors=True)


def test_doctor_missing(fixture):
    """A missing doctor script must exit non-zero with a clear message (not a
    raw traceback)."""
    env = {"GIGACODE_INSTALL_SOURCE": fixture}
    target = tempfile.mkdtemp(prefix="gigacode-doctor-missing-")
    try:
        shutil.rmtree(target)
        os.makedirs(target)
        rc, out, err = run_installer(["doctor", "dev-fixture", target], env=env)
        check("doctor missing exit non-zero", rc != 0, f"rc={rc} err={err}")
        combined = out + " " + err
        check("doctor missing names the script", "gigacode_doctor.py" in combined, combined)
        check("doctor missing no traceback", "Traceback" not in combined, combined)
    finally:
        shutil.rmtree(target, ignore_errors=True)


def test_doctor_exit_propagation(fixture):
    """A trivial stub doctor's non-zero exit code must propagate to the
    installer's return code."""
    env = {"GIGACODE_INSTALL_SOURCE": fixture}
    target = tempfile.mkdtemp(prefix="gigacode-doctor-rc-")
    try:
        doctor_script = os.path.join(target, "scripts", "gigacode_doctor.py")
        os.makedirs(os.path.dirname(doctor_script), exist_ok=True)
        with open(doctor_script, "w", encoding="utf-8") as fh:
            fh.write("import sys\nprint('STUB-EXITING-7')\nsys.exit(7)\n")
        rc, out, err = run_installer(["doctor", "dev-fixture", target], env=env)
        check("doctor exit code propagates", rc == 7, f"rc={rc} stdout={out} err={err}")
        check("doctor stub output printed", "STUB-EXITING-7" in out, out)
    finally:
        shutil.rmtree(target, ignore_errors=True)


def test_corrupt_target_manifest(fixture):
    """A corrupt (invalid JSON) target manifest -> update refuses cleanly with a
    house-style Russian error naming the manifest, no traceback."""
    env = {"GIGACODE_INSTALL_SOURCE": fixture}
    target = tempfile.mkdtemp(prefix="gigacode-corrupt-manifest-")
    try:
        shutil.rmtree(target)
        os.makedirs(target)
        rc, out, err = run_installer(
            ["install", "dev-fixture", target, "--yes"], env=env
        )
        check("corrupt install exit", rc == 0, f"rc={rc} out={out} err={err}")
        mpath = os.path.join(target, ".gigacode", "manifest.json")
        with open(mpath, "w", encoding="utf-8") as fh:
            fh.write("{ not valid json")
        rc, out, err = run_installer(
            ["update", "dev-fixture", target, "--yes"], env=env
        )
        check("corrupt update refused (rc!=0)", rc != 0,
              f"rc={rc} out={out} err={err}")
        combined = out + " " + err
        check("corrupt no traceback", "Traceback" not in combined, combined)
        check("corrupt names manifest", "manifest" in combined.lower(), combined)
        check("corrupt advises make-manifest", "make-manifest" in combined, combined)
    finally:
        shutil.rmtree(target, ignore_errors=True)


def test_stale_source(fixture):
    """A manifest-listed source file that vanished -> house-style Russian error
    naming the file and advising make-manifest (not a raw traceback)."""
    env = {"GIGACODE_INSTALL_SOURCE": fixture}
    stale_rel = "README.md"
    stale_path = os.path.join(fixture, stale_rel)
    check("stale source file exists pre-delete", os.path.isfile(stale_path))
    os.remove(stale_path)
    target = tempfile.mkdtemp(prefix="gigacode-stale-")
    try:
        shutil.rmtree(target)
        os.makedirs(target)
        rc, out, err = run_installer(
            ["install", "dev-fixture", target, "--yes"], env=env
        )
        check("stale source refused (rc!=0)", rc != 0, f"rc={rc} stdout={out} err={err}")
        combined = out + " " + err
        check("stale source names the file", stale_rel in combined, combined)
        check("stale source advises make-manifest", "make-manifest" in combined, combined)
        check("stale source no raw traceback", "Traceback" not in combined, combined)
    finally:
        shutil.rmtree(target, ignore_errors=True)


def main():
    fixture = build_fixture()
    try:
        test_make_manifest(fixture)
        target = test_install_empty(fixture)
        try:
            test_install_refuses_over_manifest(fixture, target)
            test_second_install_preserves_user_file(fixture, target)
            test_gitignore_idempotent(target)
            test_update(fixture, target)
        finally:
            shutil.rmtree(target, ignore_errors=True)
        test_confirmation_gate(fixture)
        test_doctor_passthrough(fixture)
        test_doctor_missing(fixture)
        test_doctor_exit_propagation(fixture)
        test_corrupt_target_manifest(fixture)
        test_stale_source(fixture)
    finally:
        shutil.rmtree(fixture, ignore_errors=True)
    print(f"\nAll {PASSED} install checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
