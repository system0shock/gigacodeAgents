#!/usr/bin/env python3
"""Offline tests for the session tree baseline (dirty-tree deadlock fix,
2026-08-05). Run from the module root:
    python scripts/test_tree_baseline.py

Pattern: temp dir + GIGACODE_ROOT override + real git fixtures (same as
test_stage_order.py). No session_id / no baseline => today's behavior."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATES_DIR = os.path.join(ROOT, ".gigacode", "hooks", "gates")
HOOKS_DIR = os.path.join(ROOT, ".gigacode", "hooks")
sys.path.insert(0, GATES_DIR)
PASSED = 0


def check(name, condition, detail=""):
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


def load_gate(name):
    path = os.path.join(GATES_DIR, name + ".py")
    spec = importlib.util.spec_from_file_location("test_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class root_at:
    """Context manager: point _lib.root() at a fixture tree, clean up after."""

    def __init__(self, tmp):
        self.tmp = tmp

    def __enter__(self):
        self._orig = os.environ.get("GIGACODE_ROOT")
        os.environ["GIGACODE_ROOT"] = self.tmp
        return self.tmp

    def __exit__(self, *exc):
        if self._orig is None:
            os.environ.pop("GIGACODE_ROOT", None)
        else:
            os.environ["GIGACODE_ROOT"] = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)
        return False


def make_dir():
    return tempfile.mkdtemp(prefix="treebaseline-test-")


def write_file(tmp, rel, content="x\n"):
    dest = os.path.join(tmp, *rel.split("/"))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8", newline="") as handle:
        handle.write(content)
    return rel


def git(args, tmp):
    r = subprocess.run(["git"] + args, cwd=tmp, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {r.stdout}")


def git_init(tmp):
    git(["init", "-q"], tmp)


def git_commit_all(tmp, msg="init"):
    git(["add", "-A"], tmp)
    git(["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", msg], tmp)


def test_lib_primitives():
    lib = load_gate("_lib")
    # baseline roundtrip: dirty paths + content hashes
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            write_file(tmp, "src/old.kt", "class Old\n")   # pre-existing dirt
            lib.write_tree_baseline("sess-1")
            data = lib.load_tree_baseline("sess-1")
            check("baseline_written", data is not None, "baseline missing")
            check("baseline_has_path", "src/old.kt" in data, data)
            import hashlib
            want = hashlib.sha256(b"class Old\n").hexdigest()
            check("baseline_hash", data["src/old.kt"] == want, data["src/old.kt"])
            # empty / default session ids never read/write a baseline
            check("baseline_empty_sid", lib.load_tree_baseline("") is None)
            check("baseline_default_sid", lib.load_tree_baseline("default") is None)
            # session_filter: new dirt passes, untouched pre-existing filtered,
            # MODIFIED pre-existing passes (hash differs)
            write_file(tmp, "src/new.kt", "class New\n")
            filtered = lib.session_filter(["src/old.kt", "src/new.kt"], "sess-1")
            check("filter_new_passes", "src/new.kt" in filtered, filtered)
            check("filter_preexisting_dropped", "src/old.kt" not in filtered, filtered)
            write_file(tmp, "src/old.kt", "class Old // touched by session\n")
            filtered = lib.session_filter(["src/old.kt"], "sess-1")
            check("filter_modified_preexisting_passes", filtered == ["src/old.kt"], filtered)
            # no baseline -> identity (fail-safe)
            check("filter_no_baseline_identity",
                  lib.session_filter(["a.py", "b.kt"], "no-such-session") == ["a.py", "b.kt"])
            # changed_code_files(paths=...) scopes the filter
            check("ccf_explicit_list",
                  lib.changed_code_files(["src/a.kt", "docs/x.md"]) == ["src/a.kt"])
            # nested flow trees are not production code (3531-file incident)
            check("ccf_nested_gigacode_excluded",
                  lib.changed_code_files(
                      [".acceptance-x/.gigacode/hooks/router.py",
                       "bugflow-test/openspec/changes/y/tasks.py",
                       "src/real.kt"]) == ["src/real.kt"])
            # prune keeps the newest N baselines
            for i in range(5):
                lib.write_tree_baseline("prune-%d" % i)
            lib.prune_tree_baselines(keep=3)
            left = [n for n in os.listdir(os.path.join(tmp, ".gigacode", "state"))
                    if n.startswith("tree-baseline-")]
            check("prune_keeps_three", len(left) == 3, left)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_nested_repo_paths():
    """Monorepo layout (Codex review #3): the git root is ABOVE the module
    root. git status paths are repo-root-relative, so the lib must rebase them
    onto the module root and drop entries outside it — otherwise
    session_filter hashes root()/p that does not exist (None == None) and the
    whole enforcement silently fails open."""
    lib = load_gate("_lib")
    outer = make_dir()                      # git root
    module = os.path.join(outer, "modules", "dev")
    os.makedirs(module)
    try:
        git_init(outer)
        with root_at(module):
            write_file(module, "src/in_module.kt", "class A\n")
            write_file(outer, "elsewhere/outside.kt", "class B\n")
            paths = [p for _xy, p in lib.git_status_entries()]
            check("nested_in_module_rebased", "src/in_module.kt" in paths, paths)
            check("nested_outside_dropped",
                  all("outside.kt" not in p for p in paths), paths)
            # baseline hashing works on rebased paths
            lib.write_tree_baseline("sess-nested")
            data = lib.load_tree_baseline("sess-nested")
            import hashlib
            want = hashlib.sha256(b"class A\n").hexdigest()
            check("nested_baseline_hash",
                  data.get("src/in_module.kt") == want, data)
            # session_filter detects a modification of the rebased path
            write_file(module, "src/in_module.kt", "class A2\n")
            filtered = lib.session_filter(["src/in_module.kt"], "sess-nested")
            check("nested_filter_modified",
                  filtered == ["src/in_module.kt"], filtered)
    finally:
        shutil.rmtree(outer, ignore_errors=True)


def test_symlinked_module_root_paths():
    """A linked module root must rebase against Git's physical toplevel."""
    lib = load_gate("_lib")
    outer = make_dir()
    link_root = make_dir()
    module = os.path.join(outer, "modules", "dev")
    linked_module = os.path.join(link_root, "module-link")
    os.makedirs(module)
    try:
        git_init(outer)
        try:
            if os.name == "nt":
                result = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", linked_module, module],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                if result.returncode != 0:
                    raise OSError(result.stdout)
            else:
                os.symlink(module, linked_module, target_is_directory=True)
        except (NotImplementedError, OSError) as exc:
            print(f"skip: symlinked_module_root_paths ({exc})")
            return
        with root_at(linked_module):
            write_file(module, "src/via_link.kt", "class Linked\n")
            # Git may resolve a junction before returning its toplevel. Force
            # that valid physical-path result while keeping the real status call.
            lib._TOPLEVEL_CACHE[linked_module] = os.path.realpath(outer)
            paths = [p for _xy, p in lib.git_status_entries()]
            check("symlink_module_root_rebased", "src/via_link.kt" in paths, paths)
    finally:
        shutil.rmtree(link_root, ignore_errors=True)
        shutil.rmtree(outer, ignore_errors=True)


def test_session_active_slugs():
    stage = load_gate("_stage")
    lib = load_gate("_lib")
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            # stale task: dirty artifacts, then baselined (pre-existing)
            write_file(tmp, "docs/development/stale-task/intake.json",
                       '{"task_type": "feature"}')
            write_file(tmp, "openspec/changes/stale-openspec/tasks.md", "- [ ] old\\n")
            lib.write_tree_baseline("sess-2")
            # session work: a new slug touched this session
            write_file(tmp, "docs/development/current-task/intake.json",
                       '{"task_type": "feature"}')
            active = stage.session_active_slugs("sess-2")
            check("session_slugs_current_only", active == {"current-task"}, active)
            check("global_slugs_still_see_all",
                  stage.active_slugs() == {"stale-task", "stale-openspec",
                                           "current-task"},
                  stage.active_slugs())
            # no baseline -> fallback to global activity (fail-safe)
            check("session_slugs_no_baseline_fallback",
                  stage.session_active_slugs("no-such") == stage.active_slugs())
            # modifying a stale slug's artifact this session re-activates it
            write_file(tmp, "docs/development/stale-task/intake.json",
                       '{"task_type": "feature", "resumed": true}')
            active = stage.session_active_slugs("sess-2")
            check("session_slugs_resumed", active == {"current-task", "stale-task"}, active)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_gate_tree_baseline():
    gate = load_gate("gate_tree_baseline")
    lib = load_gate("_lib")
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            write_file(tmp, "src/leftover.kt", "class Leftover\n")
            out = gate.run({"hook_event_name": "SessionStart",
                            "session_id": "sess-3"})
            check("gate_allow", out["decision"] == "allow", out)
            data = lib.load_tree_baseline("sess-3")
            check("gate_wrote_baseline", data is not None and "src/leftover.kt" in data, data)
            # non-SessionStart events are a no-op
            gate.run({"hook_event_name": "Stop", "session_id": "sess-3b"})
            check("gate_stop_noop", lib.load_tree_baseline("sess-3b") is None)
            # SessionStart without session_id is a safe no-op
            gate.run({"hook_event_name": "SessionStart"})
            check("gate_no_sid_noop", lib.load_tree_baseline("") is None)
            # Empty/default sessions must not prune machine state either.
            for index in range(50):
                write_file(tmp, ".gigacode/state/tree-baseline-extra-%d.json" % index,
                           "{}")
            state_dir = os.path.join(tmp, ".gigacode", "state")
            before = len(os.listdir(state_dir))
            gate.run({"hook_event_name": "SessionStart"})
            check("gate_no_sid_no_state_mutation",
                  len(os.listdir(state_dir)) == before, os.listdir(state_dir))
            gate.run({"hook_event_name": "SessionStart", "session_id": "default"})
            check("gate_default_no_state_mutation",
                  len(os.listdir(state_dir)) == before, os.listdir(state_dir))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_gate_tree_baseline_fail_open():
    gate = load_gate("gate_tree_baseline")
    original_write = gate._lib.write_tree_baseline
    original_prune = gate._lib.prune_tree_baselines
    calls = []
    try:
        def record_write(session_id):
            calls.append(("write", session_id))

        def record_prune(keep=50):
            calls.append(("prune", keep))

        gate._lib.write_tree_baseline = record_write
        gate._lib.prune_tree_baselines = record_prune
        out = gate.run({"hook_event_name": "SessionStart", "session_id": "sess-order"})
        check("gate_write_before_prune",
              calls == [("write", "sess-order"), ("prune", 50)], calls)
        calls.clear()
        gate.run({"hook_event_name": "SessionStart"})
        gate.run({"hook_event_name": "SessionStart", "session_id": "default"})
        check("gate_safe_noop_no_calls", calls == [], calls)

        def fail_write(session_id):
            raise OSError("write failed")

        gate._lib.write_tree_baseline = fail_write
        out = gate.run({"hook_event_name": "SessionStart", "session_id": "sess-write-fail"})
        check("gate_write_failure_allows", out["decision"] == "allow", out)

        gate._lib.write_tree_baseline = record_write

        def fail_prune(keep=50):
            raise OSError("prune failed")

        gate._lib.prune_tree_baselines = fail_prune
        out = gate.run({"hook_event_name": "SessionStart", "session_id": "sess-prune-fail"})
        check("gate_prune_failure_allows", out["decision"] == "allow", out)
    finally:
        gate._lib.write_tree_baseline = original_write
        gate._lib.prune_tree_baselines = original_prune


def test_router_config_registers_baseline_first():
    with open(os.path.join(ROOT, ".gigacode", "hooks", "router.config.json"),
              encoding="utf-8") as handle:
        config = json.load(handle)
    session_start = [r for r in config["routes"] if r.get("event") == "SessionStart"]
    check("session_start_route_exists", len(session_start) == 1, session_start)
    gates = session_start[0].get("gates", [])
    check("baseline_gate_first", gates[:1] == ["gate_tree_baseline"], gates)


def test_integrity_excludes_state_dir():
    gate = load_gate("gate_integrity")
    tmp = make_dir()
    try:
        with root_at(tmp):
            gig = os.path.join(tmp, ".gigacode")
            os.makedirs(os.path.join(gig, "state"))
            write_file(tmp, ".gigacode/state/tree-baseline-x.json", "{}")
            write_file(tmp, ".gigacode/hooks/gates/dummy.py", "x = 1\n")
            files = gate.enforcement_files(gig)
            check("state_not_enforcement",
                  all(not f.startswith("state/") for f in files), files)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    test_lib_primitives()
    test_nested_repo_paths()
    test_session_active_slugs()
    test_symlinked_module_root_paths()
    test_gate_tree_baseline()
    test_gate_tree_baseline_fail_open()
    test_router_config_registers_baseline_first()
    test_integrity_excludes_state_dir()
    print(f"\nAll {PASSED} tree-baseline checks passed")


if __name__ == "__main__":
    main()
