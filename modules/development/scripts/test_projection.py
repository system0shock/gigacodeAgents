#!/usr/bin/env python3
"""Offline unit tests for projection.py. Run from the repo root:
    python scripts/test_projection.py

projection.py is loaded in-process; each test builds a throwaway template root
in a temp dir and points _lib.root() at it via the GIGACODE_ROOT env override
(same pattern as test_stage_order.py)."""
import importlib.util
import json
import os
import shutil
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS_DIR = os.path.join(ROOT, ".gigacode", "hooks")
PASSED = 0


def load_projection():
    path = os.path.join(HOOKS_DIR, "projection.py")
    spec = importlib.util.spec_from_file_location("projection_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(name, condition, detail=""):
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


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


def make_root(journal_lines=None, state=None, config=None, stages=None,
              contracts=None, dev_dirs=None):
    """Temp root. All args optional:
      journal_lines: list[str] -> .gigacode/logs/decisions.jsonl
      state:   dict -> .gigacode/logs/router-state.json
      config:  dict -> .gigacode/hooks/router.config.json
      stages:  dict -> .gigacode/stages.json
      contracts: {slug: dict} -> docs/development/<slug>/contract.json
      dev_dirs: list[str] -> empty docs/development/<slug>/ dirs (for slug resolve)
    """
    tmp = tempfile.mkdtemp(prefix="projection-test-")

    def _write(rel, obj):
        dest = os.path.join(tmp, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as h:
            h.write(obj if isinstance(obj, str) else json.dumps(obj))

    if journal_lines is not None:
        logs = os.path.join(tmp, ".gigacode", "logs")
        os.makedirs(logs)
        with open(os.path.join(logs, "decisions.jsonl"), "w", encoding="utf-8") as h:
            h.write("\n".join(journal_lines) + ("\n" if journal_lines else ""))
    if state is not None:
        _write(".gigacode/logs/router-state.json", state)
    if config is not None:
        _write(".gigacode/hooks/router.config.json", config)
    if stages is not None:
        _write(".gigacode/stages.json", stages)
    for slug, body in (contracts or {}).items():
        _write(f"docs/development/{slug}/contract.json", body)
    for slug in (dev_dirs or []):
        os.makedirs(os.path.join(tmp, "docs", "development", slug), exist_ok=True)
    return tmp


STAGES_FIXTURE = {
    "version": 1,
    "stages": [
        {"id": "intake", "order": 0,
         "writes": ["docs/development/*/intake.json"], "entry_requires": []},
        {"id": "contract", "order": 1,
         "writes": ["docs/development/*/contract.json"],
         "entry_requires": [{"type": "approval", "stage": "intake"}]},
    ],
}


def rec(**kw):
    base = {"session_id": "", "feature": "", "agent": "", "kind": "final",
            "event": "PreToolUse", "tool": "Edit", "decision": "allow",
            "ts": "2026-06-25T10:00:00+0300"}
    base.update(kw)
    return json.dumps(base, ensure_ascii=False)


def test_journal_reader():
    proj = load_projection()
    # missing journal -> [] (no crash)
    with root_at(make_root(journal_lines=None)):
        check("missing_journal_empty", proj.read_decisions() == [])
    # broken lines are skipped; good lines parsed; tail_n respected; oldest-first
    lines = [rec(decision="allow", tool="A"),
             "{ this is not json",
             "",
             rec(decision="block", tool="B"),
             rec(decision="ask", tool="C")]
    with root_at(make_root(journal_lines=lines)):
        out = proj.read_decisions(tail_n=2)
        check("skips_broken_and_tails", len(out) == 2, out)
        check("tail_oldest_first",
              out[0]["tool"] == "B" and out[1]["tool"] == "C", out)
    # latest_session picks the last non-empty session_id
    lines = [rec(session_id="s-1"), rec(session_id=""), rec(session_id="s-2")]
    with root_at(make_root(journal_lines=lines)):
        decisions = proj.read_decisions(tail_n=10)
        check("latest_session", proj.latest_session(decisions) == "s-2",
              proj.latest_session(decisions))
        check("latest_session_none", proj.latest_session([]) is None)


def test_budget():
    proj = load_projection()
    with root_at(make_root(config={"stop_block_budget": 2},
                           state={"stop:s-9": 1})):
        b = proj.read_budget("s-9")
        check("budget_used_limit", b == {"used": 1, "limit": 2}, b)
    with root_at(make_root()):  # nothing present
        b = proj.read_budget("s-9")
        check("budget_no_data", b == {"used": None, "limit": None}, b)


def test_scope():
    proj = load_projection()
    contract = {"scope_globs": ["src/cards/**"], "modules": ["cards"]}
    with root_at(make_root(contracts={"card": contract})):
        s = proj.read_scope("card")
        check("scope_present",
              s == {"scope_globs": ["src/cards/**"], "modules": ["cards"]}, s)
    with root_at(make_root()):
        check("scope_absent", proj.read_scope("card") is None)
        check("scope_no_slug", proj.read_scope(None) is None)


def test_resolve_slug():
    proj = load_projection()
    with root_at(make_root(dev_dirs=["alpha", "beta"])):
        slug, cands = proj.resolve_slug(None)
        check("slug_auto_picks_one", slug in ("alpha", "beta"), slug)
        check("slug_lists_all", sorted(cands) == ["alpha", "beta"], cands)
    with root_at(make_root(dev_dirs=["alpha"])):
        check("slug_explicit", proj.resolve_slug("zzz") == ("zzz", ["zzz"]))
    with root_at(make_root()):
        check("slug_none", proj.resolve_slug(None) == (None, []))


def _sha_of_file(path):
    """Hash the bytes actually on disk (post text-mode write, which can
    translate line endings, e.g. \\n -> \\r\\n on Windows), not the source
    string -- read_apply_ready compares against the file's real sha256."""
    import hashlib
    with open(path, "rb") as h:
        return hashlib.sha256(h.read()).hexdigest()


def test_read_apply_ready():
    proj = load_projection()
    # absent apply-ready.json -> None
    with root_at(make_root(dev_dirs=["card"])):
        check("apply_ready_absent_none", proj.read_apply_ready("card") is None)
        check("apply_ready_no_slug_none", proj.read_apply_ready(None) is None)
    # ready + tasks.md sha matches the stored tree -> "ready"
    tasks_text = "# Tasks\n- [ ] a\n"
    tmp = make_root(dev_dirs=["card"])
    with root_at(tmp):
        os.makedirs(os.path.join(tmp, "openspec", "changes", "card"), exist_ok=True)
        tasks_path = os.path.join(tmp, "openspec", "changes", "card", "tasks.md")
        with open(tasks_path, "w", encoding="utf-8") as h:
            h.write(tasks_text)
        apply_ready = {"state": "ready",
                       "tree": {"openspec/changes/card/tasks.md": _sha_of_file(tasks_path)}}
        with open(os.path.join(tmp, "docs", "development", "card", "apply-ready.json"),
                  "w", encoding="utf-8") as h:
            json.dump(apply_ready, h)
        check("apply_ready_fresh", proj.read_apply_ready("card") == "ready",
              proj.read_apply_ready("card"))
        # tasks.md changed after materialization -> stale tree -> "pending"
        with open(os.path.join(tmp, "openspec", "changes", "card", "tasks.md"),
                  "w", encoding="utf-8") as h:
            h.write(tasks_text + "- [x] b\n")
        check("apply_ready_stale_pending", proj.read_apply_ready("card") == "pending",
              proj.read_apply_ready("card"))
    # malformed JSON -> None (fail-open, same as _read_json elsewhere)
    tmp2 = make_root(dev_dirs=["card"])
    with root_at(tmp2):
        with open(os.path.join(tmp2, "docs", "development", "card", "apply-ready.json"),
                  "w", encoding="utf-8") as h:
            h.write("{ not json")
        check("apply_ready_broken_json_none", proj.read_apply_ready("card") is None)


def test_read_stage():
    proj = load_projection()
    with root_at(make_root(stages=STAGES_FIXTURE)):
        st = proj.read_stage("card")  # no intake approval -> contract not enterable
        ids = [s["id"] for s in st["stages"]]
        check("stage_lists_stages", ids == ["intake", "contract"], ids)
        check("stage_current_intake", st["current"] == "intake", st["current"])
    with root_at(make_root()):  # no stages.json
        check("stage_no_data", proj.read_stage("card") == {"current": None, "stages": []})


def test_collect():
    proj = load_projection()
    lines = [rec(session_id="s-7", kind="gate", gate="gate_lint", decision="block",
                 reason="ktlint", tool="Edit")]
    with root_at(make_root(journal_lines=lines, stages=STAGES_FIXTURE,
                           config={"stop_block_budget": 2}, state={"stop:s-7": 1},
                           contracts={"card": {"scope_globs": ["src/**"], "modules": ["c"]}},
                           dev_dirs=["card"])):
        snap = proj.collect(tail_n=5)
        check("collect_session", snap["session"] == "s-7", snap["session"])
        check("collect_slug", snap["slug"] == "card", snap["slug"])
        check("collect_budget", snap["budget"] == {"used": 1, "limit": 2}, snap["budget"])
        check("collect_decisions", len(snap["decisions"]) == 1, snap["decisions"])
        check("collect_scope", snap["scope"]["modules"] == ["c"], snap["scope"])
        check("collect_stage_current", snap["stage"]["current"] == "intake",
              snap["stage"])
        check("collect_apply_ready_key", "apply_ready" in snap, snap)
        check("collect_apply_ready_none_without_artifact", snap["apply_ready"] is None,
              snap["apply_ready"])


def test_render():
    proj = load_projection()
    snap = {
        "session": "s-7", "slug": "card", "slug_candidates": ["card", "other"],
        "stage": {"current": "contract",
                  "stages": [
                      {"id": "intake", "order": 0, "enterable": True,
                       "met": [], "unmet": []},
                      {"id": "contract", "order": 1, "enterable": True,
                       "met": ["approval:intake"], "unmet": []},
                      {"id": "implement", "order": 3, "enterable": False,
                       "met": [], "unmet": ["approval:contract"]}]},
        "budget": {"used": 1, "limit": 2},
        "decisions": [
            {"ts": "2026-06-25T14:02:30+0300", "kind": "gate", "decision": "ask",
             "gate": "git_guard", "tool": "Bash", "reason": "writes .github/"},
            {"ts": "2026-06-25T14:03:01+0300", "kind": "gate", "decision": "block",
             "gate": "gate_stage_order", "tool": "Edit",
             "reason": "стадия 'implement' не разблокирована"}],
        "scope": {"scope_globs": ["src/cards/**"], "modules": ["cards"]},
    }
    out = proj.render_snapshot(snap, color=False)
    check("render_has_session", "s-7" in out, out)
    check("render_current_stage", "contract" in out, out)
    check("render_budget", "1/2" in out, out)
    check("render_scope_glob", "src/cards/**" in out, out)
    check("render_decision_reason", "git_guard" in out and "block" in out, out)
    check("render_multi_hint", "other" in out, out)  # >1 candidate -> hint lists them
    check("render_no_ansi_when_off", "\x1b[" not in out, repr(out))
    # empty/None snapshot must not crash
    blank = {"session": None, "slug": None, "slug_candidates": [],
             "stage": {"current": None, "stages": []},
             "budget": {"used": None, "limit": None}, "decisions": [], "scope": None}
    blank_out = proj.render_snapshot(blank, color=False)
    check("render_blank_ok", isinstance(blank_out, str) and blank_out, repr(blank_out))
    # color=True emits ANSI for a block/ask decision
    colored = proj.render_snapshot(snap, color=True)
    check("render_ansi_when_on", "\x1b[" in colored)


def test_render_decision():
    proj = load_projection()
    # block with reason -> two lines joined by newline: head + indent-arrow
    obj_block = {"ts": "2026-06-25T14:03:01+0300", "kind": "gate",
                 "decision": "block", "gate": "gate_stage_order",
                 "tool": "Edit", "reason": "стадия 'implement' не разблокирована"}
    out = proj.render_decision(obj_block, color=False)
    check("render_decision_gate", "gate_stage_order" in out, out)
    check("render_decision_block", "block" in out, out)
    check("render_decision_reason_present", "стадия" in out, out)
    # allow with no reason -> single line, no arrow, no newline
    obj_allow = {"ts": "2026-06-25T14:02:30+0300", "kind": "gate",
                 "decision": "allow", "gate": "git_guard",
                 "tool": "Bash"}
    out2 = proj.render_decision(obj_allow, color=False)
    check("render_decision_no_arrow", "→" not in out2, out2)
    check("render_decision_single_line", "\n" not in out2, repr(out2))


def test_tail_reader():
    proj = load_projection()
    tmp = make_root(journal_lines=[rec(tool="A"), rec(tool="B")])
    try:
        with root_at(tmp):
            path = proj.log_path()
            recs, off = proj.read_from_offset(path, 0)
            check("tail_reads_all", [r["tool"] for r in recs] == ["A", "B"], recs)
            # append a line; only the new one comes back
            with open(path, "a", encoding="utf-8") as h:
                h.write(rec(tool="C") + "\n")
            recs2, off2 = proj.read_from_offset(path, off)
            check("tail_incremental", [r["tool"] for r in recs2] == ["C"], recs2)
            check("tail_offset_advances", off2 > off)
            # truncate below the old offset -> re-read from start
            with open(path, "w", encoding="utf-8") as h:
                h.write(rec(tool="Z") + "\n")
            recs3, _ = proj.read_from_offset(path, off2)
            check("tail_truncation_reread", [r["tool"] for r in recs3] == ["Z"], recs3)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # missing file -> ([], offset)
    with root_at(make_root()):
        check("tail_missing_file", proj.read_from_offset(proj.log_path(), 0) == ([], 0))


def test_main_oneshot(capsys=None):
    proj = load_projection()
    import io
    import contextlib
    with root_at(make_root(journal_lines=[rec(session_id="s-1", tool="A")],
                           stages=STAGES_FIXTURE, config={"stop_block_budget": 2},
                           dev_dirs=["card"])):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = proj.main(["--slug", "card", "--tail", "3"])
        out = buf.getvalue()
    check("main_returns_zero", code == 0, code)
    check("main_prints_session", "s-1" in out, out)
    check("main_prints_stage", "stage" in out, out)


def _hash_tree(root):
    import hashlib
    digest = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            digest.update(os.path.relpath(full, root).encode("utf-8"))
            with open(full, "rb") as h:
                digest.update(h.read())
    return digest.hexdigest()


def test_read_only_invariant():
    proj = load_projection()
    # A fixture WITHOUT a git repo and WITHOUT logs is the trap: a journaling
    # reader would CREATE decisions.jsonl on a git miss. Prove nothing appears.
    tmp = make_root(stages=STAGES_FIXTURE, config={"stop_block_budget": 2},
                    contracts={"card": {"scope_globs": ["src/**"], "modules": ["c"]}},
                    dev_dirs=["card"])
    try:
        with root_at(tmp):
            before = _hash_tree(tmp)
            snap = proj.collect(slug="card", tail_n=8)
            _ = proj.render_snapshot(snap, color=False)
            import io
            import contextlib
            with contextlib.redirect_stdout(io.StringIO()):
                proj.follow(slug="card", interval=0, _max_polls=2)  # exercise tail loop
            after = _hash_tree(tmp)
        check("read_only_no_writes", before == after,
              "projection mutated the tree (read-only invariant broken)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_journal_reader()
    test_budget()
    test_scope()
    test_resolve_slug()
    test_read_apply_ready()
    test_read_stage()
    test_collect()
    test_render()
    test_render_decision()
    test_tail_reader()
    test_main_oneshot()
    test_read_only_invariant()
    print(f"\n{PASSED} checks passed")
