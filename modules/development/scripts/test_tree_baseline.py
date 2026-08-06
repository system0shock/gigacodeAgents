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


def test_existing_unhashable_path_invalidates_baseline():
    """An existing dirty path whose bytes cannot be read must invalidate the
    entire snapshot. Keeping a None hash would make None == None disappear
    from every session-scoped Stop trigger."""
    lib = load_gate("_lib")
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            rel = write_file(tmp, "src/unreadable.kt", "class Locked\n")
            # Seed the target to prove a failed replacement cannot leave an
            # older, apparently valid baseline behind for this session id.
            lib.write_tree_baseline("sess-unreadable")
            original_hash = lib.file_sha256
            target = os.path.normcase(os.path.normpath(
                os.path.join(tmp, *rel.split("/"))))
            try:
                def unreadable(path):
                    if os.path.normcase(os.path.normpath(path)) == target:
                        return None
                    return original_hash(path)

                lib.file_sha256 = unreadable
                lib.write_tree_baseline("sess-unreadable")
                baseline = lib.load_tree_baseline("sess-unreadable")
                check("baseline_existing_unhashable_invalidated",
                      baseline is None, baseline)
            finally:
                lib.file_sha256 = original_hash
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_absent_deletion_and_existing_unhashable_filtering():
    """None is a stable baseline value only while the path is truly absent.
    A tracked deletion can remain foreign, but a reappeared path belongs to
    the session even when its current bytes cannot be hashed."""
    lib = load_gate("_lib")
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            rel = write_file(tmp, "src/deleted.kt", "class Deleted\n")
            git_commit_all(tmp)
            target_path = os.path.join(tmp, *rel.split("/"))
            os.remove(target_path)
            lib.write_tree_baseline("sess-deleted")
            baseline = lib.load_tree_baseline("sess-deleted")
            check("baseline_tracked_deletion_is_absent",
                  baseline is not None and baseline.get(rel) is None, baseline)
            check("filter_untouched_tracked_deletion_stable",
                  lib.session_filter([rel], "sess-deleted") == [], baseline)

            write_file(tmp, rel, "class Reappeared\n")
            original_hash = lib.file_sha256
            target = os.path.normcase(os.path.normpath(target_path))
            try:
                def unreadable(path):
                    if os.path.normcase(os.path.normpath(path)) == target:
                        return None
                    return original_hash(path)

                lib.file_sha256 = unreadable
                filtered = lib.session_filter([rel], "sess-deleted")
                check("filter_existing_unhashable_is_session_owned",
                      filtered == [rel], filtered)
            finally:
                lib.file_sha256 = original_hash
            check("filter_reappeared_deletion_is_session_owned",
                  lib.session_filter([rel], "sess-deleted") == [rel],
                  lib.session_filter([rel], "sess-deleted"))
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
            # Session work: a reserved docs parking directory is not a task,
            # while an underscore-prefixed OpenSpec slug keeps normal behavior.
            write_file(tmp, "docs/development/_paused/intake.json",
                       '{"task_type": "feature"}')
            write_file(tmp, "openspec/changes/_kept/tasks.md", "- [ ] new\\n")
            write_file(tmp, "docs/development/current-task/intake.json",
                       '{"task_type": "feature"}')
            active = stage.session_active_slugs("sess-2")
            check("session_slugs_reserved_docs_excluded",
                  active == {"current-task", "_kept"}, active)
            check("global_slugs_still_see_all",
                  stage.active_slugs() == {"stale-task", "stale-openspec",
                                           "current-task", "_kept"},
                  stage.active_slugs())
            # no baseline -> fallback to global activity (fail-safe)
            check("session_slugs_no_baseline_fallback",
                  stage.session_active_slugs("no-such") == stage.active_slugs())
            # modifying a stale slug's artifact this session re-activates it
            write_file(tmp, "docs/development/stale-task/intake.json",
                       '{"task_type": "feature", "resumed": true}')
            active = stage.session_active_slugs("sess-2")
            check("session_slugs_resumed",
                  active == {"current-task", "stale-task", "_kept"}, active)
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


STOP_STAGES = {
    "version": 1,
    "intake_required": {"feature": []},
    "contract_required": ["scope_globs", "modules"],
    "stages": [
        {"id": "intake", "order": 0,
         "writes": ["docs/development/*/intake.json",
                    "openspec/changes/*/proposal.md"],
         "entry_requires": []},
        {"id": "contract", "order": 1,
         "writes": ["docs/development/*/contract.json",
                    "openspec/changes/*/tasks.md"],
         "entry_requires": [{"type": "approval", "stage": "intake"}]},
        {"id": "implement", "order": 2, "writes": [],
         "entry_requires": [{"type": "approval", "stage": "contract"}]},
    ],
}
FEAT_INTAKE = json.dumps({"task_type": "feature"})
CONTRACT_CARDS = json.dumps({"scope_globs": ["src/cards/**"], "modules": ["cards"]})


def _stop_fixture(files=None, approvals=None):
    """Git fixture: stages.json + files; everything stays UNCOMMITTED (dirty)
    unless the test commits explicitly."""
    tmp = make_dir()
    gig = os.path.join(tmp, ".gigacode")
    os.makedirs(gig)
    with open(os.path.join(gig, "stages.json"), "w", encoding="utf-8") as h:
        json.dump(STOP_STAGES, h)
    for rel, content in (files or {}).items():
        write_file(tmp, rel, content)
    for stage, slug in (approvals or []):
        ad = os.path.join(gig, "approvals", slug)
        os.makedirs(ad, exist_ok=True)
        with open(os.path.join(ad, stage + ".ok"), "w", encoding="utf-8") as h:
            json.dump({"stage": stage, "slug": slug, "sha256_map": {}}, h)
    git_init(tmp)
    return tmp


def _approval_bound(tmp, stage, slug):
    """Rewrite the marker with a REAL sha256_map over the candidate artifacts
    present on disk (mirror of confirm.write_approval)."""
    import hashlib
    candidates = {
        "intake": ["docs/development/%s/intake.json"],
        "contract": ["docs/development/%s/contract.json"],
    }
    smap = {}
    for tmpl in candidates.get(stage, []):
        rel = tmpl % slug
        src = os.path.join(tmp, *rel.split("/"))
        if os.path.isfile(src):
            with open(src, "rb") as h:
                smap[rel] = hashlib.sha256(h.read()).hexdigest()
    ad = os.path.join(tmp, ".gigacode", "approvals", slug)
    os.makedirs(ad, exist_ok=True)
    with open(os.path.join(ad, stage + ".ok"), "w", encoding="utf-8") as h:
        json.dump({"stage": stage, "slug": slug, "sha256_map": smap}, h)


def test_stop_dirty_tree_no_deadlock():
    """User scenario 1+2: session starts in a tree full of foreign dirt
    (untracked code leftovers + a stale unclosed task). The session creates
    only its own intake -> Stop must ALLOW."""
    g = load_gate("gate_stage_order")
    tmp = _stop_fixture(files={
        # foreign untracked code leftovers (3531-file incident shape)
        "scratch/leftover1.py": "x = 1\n",
        "scratch/leftover2.kt": "class L\n",
        # stale unclosed task with a premature contract artifact
        "docs/development/stale-task/contract.json": CONTRACT_CARDS,
        "openspec/changes/stale-openspec/tasks.md": "- [ ] old\n",
    })
    try:
        with root_at(tmp):
            lib = load_gate("_lib")
            lib.write_tree_baseline("sess-dirty")
            # the session's own first step: intake for a new slug
            write_file(tmp, "docs/development/fresh-task/intake.json", FEAT_INTAKE)
            out = g.run({"hook_event_name": "Stop", "session_id": "sess-dirty"})
            check("dirty_tree_stop_allow", out["decision"] == "allow", out)
            # same tree WITHOUT a baseline (fail-safe) still blocks (today)
            out2 = g.run({"hook_event_name": "Stop", "session_id": "no-baseline"})
            check("no_baseline_still_blocks", out2["decision"] == "block", out2)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_stop_premature_code_this_session_blocks():
    """The session's OWN premature code (no approved contract) still blocks,
    names the slug, and no longer recommends the git_guard-blocked checkout."""
    g = load_gate("gate_stage_order")
    tmp = _stop_fixture()
    try:
        with root_at(tmp):
            lib = load_gate("_lib")
            lib.write_tree_baseline("sess-pre")
            # the session's own work: intake + premature code
            write_file(tmp, "docs/development/fresh-task/intake.json", FEAT_INTAKE)
            write_file(tmp, "src/cards/X.kt", "class X\n")  # premature code
            out = g.run({"hook_event_name": "Stop", "session_id": "sess-pre"})
            check("premature_code_block", out["decision"] == "block", out)
            check("premature_names_slug", "fresh-task" in out["reason"], out["reason"])
            check("no_checkout_advice", "git checkout" not in out["reason"], out["reason"])
            check("diagnostics_present", "Диагностика дерева" in out["reason"], out["reason"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_stop_multisession_implement():
    """Multi-session task: all artifacts pre-existing (baselined), this session
    only changes in-scope code -> Stop must ALLOW (the approved contract comes
    from the GLOBAL active set, not just session-touched artifacts)."""
    g = load_gate("gate_stage_order")
    tmp = _stop_fixture(files={
        "docs/development/card/intake.json": FEAT_INTAKE,
        "docs/development/card/contract.json": CONTRACT_CARDS,
        "openspec/changes/card/tasks.md": "# Tasks\n\n- [ ] do it\n",
        "src/cards/X.kt": "class X\n",
    }, approvals=[("intake", "card"), ("contract", "card")])
    try:
        with root_at(tmp):
            _approval_bound(tmp, "intake", "card")
            _approval_bound(tmp, "contract", "card")
            lib = load_gate("_lib")
            lib.write_tree_baseline("sess-s2")
            # session 2: only an in-scope code change, no artifact touched yet
            write_file(tmp, "src/cards/X.kt", "class X { fun f() {} }\n")
            os.environ["OPENSPEC_BIN"] = os.path.join(tmp, "missing-openspec")
            try:
                out = g.run({"hook_event_name": "Stop", "session_id": "sess-s2"})
            finally:
                os.environ.pop("OPENSPEC_BIN", None)
            check("multisession_implement_allow", out["decision"] == "allow", out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_stop_session_out_of_scope_blocks():
    """Codex review #2: implement-phase session with an approved contract —
    an out-of-scope code change made THIS session BLOCKS Stop (the session is
    responsible for everything in its delta; the write-time scope_guard does
    not see shell writes, so the Stop invariant stays the backstop)."""
    g = load_gate("gate_stage_order")
    tmp = _stop_fixture(files={
        "docs/development/card/intake.json": FEAT_INTAKE,
        "docs/development/card/contract.json": CONTRACT_CARDS,
        "openspec/changes/card/tasks.md": "# Tasks\n\n- [ ] do it\n",
        "src/cards/X.kt": "class X\n",
    }, approvals=[("intake", "card"), ("contract", "card")])
    try:
        with root_at(tmp):
            _approval_bound(tmp, "intake", "card")
            _approval_bound(tmp, "contract", "card")
            lib = load_gate("_lib")
            lib.write_tree_baseline("sess-oos")
            # this session writes an out-of-scope file
            write_file(tmp, "src/other/Y.kt", "class Y\n")
            os.environ["OPENSPEC_BIN"] = os.path.join(tmp, "missing-openspec")
            try:
                out = g.run({"hook_event_name": "Stop", "session_id": "sess-oos"})
            finally:
                os.environ.pop("OPENSPEC_BIN", None)
            check("session_out_of_scope_block", out["decision"] == "block", out)
            check("session_out_of_scope_named",
                  "src/other/Y.kt" in out["reason"], out["reason"])
            # in-scope change instead -> allow (same fixture, fresh baseline)
            write_file(tmp, "src/cards/X.kt", "class X { fun f() {} }\n")
            os.remove(os.path.join(tmp, "src", "other", "Y.kt"))
            lib.write_tree_baseline("sess-inscope")
            write_file(tmp, "src/cards/X.kt", "class X { fun g() {} }\n")
            os.environ["OPENSPEC_BIN"] = os.path.join(tmp, "missing-openspec")
            try:
                out = g.run({"hook_event_name": "Stop", "session_id": "sess-inscope"})
            finally:
                os.environ.pop("OPENSPEC_BIN", None)
            check("session_in_scope_allow", out["decision"] == "allow", out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_spec_structure_session_scoped():
    g = load_gate("gate_spec_structure")
    lib = load_gate("_lib")
    # Pre-existing code dirt + no OpenSpec change + baseline -> allow.
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            write_file(tmp, "scratch/old.py", "x = 1\n")
            lib.write_tree_baseline("sess-spec")
            out = g.run({"hook_event_name": "Stop", "session_id": "sess-spec"})
            check("spec_preexisting_dirt_allow", out["decision"] == "allow", out)
            # Session adds code without an OpenSpec change -> block (flow-skip).
            write_file(tmp, "src/new.kt", "class N\n")
            out = g.run({"hook_event_name": "Stop", "session_id": "sess-spec"})
            check("spec_session_code_block", out["decision"] == "block", out)
            # No baseline -> today's behavior (block on any code change).
            out = g.run({"hook_event_name": "Stop", "session_id": "no-baseline"})
            check("spec_no_baseline_block", out["decision"] == "block", out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


BUG_INTAKE_SCOPED = json.dumps({
    "task_type": "bug", "behavior_change": False,
    "expected_basis": "obvious-defect", "expected_ref": "ref",
    "root_cause_status": "identified", "repro_status": "reproduced",
    "scope_globs": ["src/bugs/**"], "modules": ["bugs"]})


def test_spec_structure_bug_continuation():
    """Multi-session bug Tier 0/1: confirmed intake pre-existing (baselined),
    this session changes in-scope code, no OpenSpec change (by design) ->
    exempt -> allow. Out-of-scope session code -> NOT exempt -> block."""
    g = load_gate("gate_spec_structure")
    lib = load_gate("_lib")
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            write_file(tmp, "docs/development/bugfix/intake.json", BUG_INTAKE_SCOPED)
            _approval_bound(tmp, "intake", "bugfix")
            lib.write_tree_baseline("sess-bug")
            write_file(tmp, "src/bugs/Fix.kt", "class Fix\n")
            out = g.run({"hook_event_name": "Stop", "session_id": "sess-bug"})
            check("spec_bug_continuation_allow", out["decision"] == "allow", out)
            write_file(tmp, "src/elsewhere/Other.kt", "class O\n")
            out = g.run({"hook_event_name": "Stop", "session_id": "sess-bug"})
            check("spec_bug_out_of_scope_block", out["decision"] == "block", out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_vdo_session_scoped_and_parking():
    g = load_gate("validate_development_output")
    lib = load_gate("_lib")
    # Stale task dir without verification.md + pre-existing prod code:
    # with a baseline the session owes nothing -> allow.
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            write_file(tmp, "docs/development/old-task/journal.md", "old work\n")
            write_file(tmp, "src/prod.kt", "class P\n")
            lib.write_tree_baseline("sess-vdo")
            out = g.run({"hook_event_name": "Stop", "session_id": "sess-vdo"})
            check("vdo_preexisting_allow", out["decision"] == "allow", out)
            # No baseline -> today's block (missing verification.md).
            out = g.run({"hook_event_name": "Stop", "session_id": "no-baseline"})
            check("vdo_no_baseline_block", out["decision"] == "block", out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # _paused is a parking dir, never a task (2026-08-05 incident).
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            lib.write_tree_baseline("sess-parked")
            write_file(tmp, "docs/development/_paused/journal.md", "parked\n")
            write_file(tmp, "src/new.kt", "class N\n")
            out = g.run({"hook_event_name": "Stop", "session_id": "sess-parked"})
            check("vdo_paused_not_a_task",
                  out["decision"] == "allow"
                  or "_paused" not in out.get("reason", ""), out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_build_verdict_repro_session_scoped():
    lib = load_gate("_lib")
    # gate_build: pre-existing code dirt does not engage the build
    gb = load_gate("gate_build")
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            write_file(tmp, "src/old.kt", "class O\n")
            lib.write_tree_baseline("sess-build")
            write_file(tmp, ".gigacode/quality-gates.json", json.dumps(
                {"build": {"command": "python -c \"exit(1)\""}}))
            out = gb.run({"hook_event_name": "Stop", "session_id": "sess-build"})
            check("build_preexisting_skip", out["decision"] == "allow", out)
            write_file(tmp, "src/new.kt", "class N\n")
            out = gb.run({"hook_event_name": "Stop", "session_id": "sess-build"})
            check("build_session_code_runs", out["decision"] == "block", out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # gate_repro: a stale bug slug's repro-request is not re-run for a fresh
    # session (machine writes must not re-activate stale slugs)
    gr = load_gate("gate_repro")
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            write_file(tmp, "docs/development/stale-bug/intake.json", json.dumps(
                {"task_type": "bug", "behavior_change": False,
                 "expected_basis": "obvious-defect", "expected_ref": "r",
                 "root_cause_status": "identified", "repro_status": "reproduced"}))
            write_file(tmp, "docs/development/stale-bug/repro-request.json",
                       json.dumps({"test_id": "T", "test_files": ["t.py"]}))
            lib.write_tree_baseline("sess-repro")
            gr.run({"hook_event_name": "Stop", "session_id": "sess-repro"})
            check("repro_stale_slug_not_produced",
                  not os.path.exists(os.path.join(
                      tmp, "docs", "development", "stale-bug", "repro.json")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # Reserved docs/development directories are storage, never producer
    # targets, even when this session writes Tier 0/1-looking artifacts there.
    gv = load_gate("gate_verdict")
    tmp = make_dir()
    try:
        with root_at(tmp):
            git_init(tmp)
            lib.write_tree_baseline("sess-parked-producers")
            write_file(tmp, "docs/development/_paused/intake.json", json.dumps(
                {"task_type": "bug", "behavior_change": False,
                 "expected_basis": "obvious-defect", "expected_ref": "r",
                 "root_cause_status": "identified", "repro_status": "reproduced"}))
            write_file(tmp, "docs/development/_paused/repro-request.json",
                       json.dumps({"test_id": "T", "test_files": ["t.py"]}))
            event = {"hook_event_name": "Stop",
                     "session_id": "sess-parked-producers"}
            gr.run(event)
            gv.run(event)
            facts = [os.path.exists(os.path.join(
                         tmp, "docs", "development", "_paused", name))
                     for name in ("repro.json", "verdict.json")]
            check("reserved_parking_no_machine_facts",
                  facts == [False, False], facts)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_context_inject_session_steer():
    gate = load_gate("gate_context_inject")
    lib = load_gate("_lib")
    tmp = make_dir()
    try:
        with root_at(tmp):
            gig = os.path.join(tmp, ".gigacode")
            os.makedirs(gig)
            with open(os.path.join(gig, "stages.json"), "w", encoding="utf-8") as h:
                json.dump(STOP_STAGES, h)
            git_init(tmp)
            # stale task artifacts: dirty, but baselined (pre-existing)
            write_file(tmp, "docs/development/stale-task/intake.json",
                       '{"task_type": "feature"}')
            lib.write_tree_baseline("sess-steer")
            # This session touches reserved parking plus its own task. Parking
            # must not turn a single-task steer into a multi-feature warning.
            write_file(tmp, "docs/development/_paused/intake.json",
                       '{"task_type": "feature"}')
            write_file(tmp, "docs/development/current/intake.json",
                       '{"task_type": "feature"}')
            steer = gate.stage_steer({"session_id": "sess-steer"})
            check("steer_session_scoped",
                  "current" in steer and "stale-task" not in steer, steer)
            check("steer_reserved_parking_ignored",
                  "_paused" not in steer
                  and "несколько активных фич" not in steer, steer)
            check("steer_no_worktree_advice", "worktree" not in steer, steer)
            # session touching two slugs -> the multi-feature warning (no worktree)
            write_file(tmp, "docs/development/second/intake.json",
                       '{"task_type": "feature"}')
            steer = gate.stage_steer({"session_id": "sess-steer"})
            check("steer_multi_warns",
                  "несколько активных фич" in steer and "worktree" not in steer, steer)
            # no baseline -> today's global behavior (warning on 3 slugs)
            steer = gate.stage_steer({"session_id": "no-baseline"})
            check("steer_no_baseline_global", "несколько активных фич" in steer, steer)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    test_lib_primitives()
    test_existing_unhashable_path_invalidates_baseline()
    test_absent_deletion_and_existing_unhashable_filtering()
    test_nested_repo_paths()
    test_session_active_slugs()
    test_symlinked_module_root_paths()
    test_gate_tree_baseline()
    test_gate_tree_baseline_fail_open()
    test_router_config_registers_baseline_first()
    test_integrity_excludes_state_dir()
    test_stop_dirty_tree_no_deadlock()
    test_stop_premature_code_this_session_blocks()
    test_stop_multisession_implement()
    test_stop_session_out_of_scope_blocks()
    test_spec_structure_session_scoped()
    test_spec_structure_bug_continuation()
    test_vdo_session_scoped_and_parking()
    test_build_verdict_repro_session_scoped()
    test_context_inject_session_steer()
    print(f"\nAll {PASSED} tree-baseline checks passed")


if __name__ == "__main__":
    main()
