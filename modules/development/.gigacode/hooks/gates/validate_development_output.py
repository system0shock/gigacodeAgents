#!/usr/bin/env python3
"""Development-output gate (Stop): validate the docs/development/<slug>/ task
artifacts.

Triggers from the working tree / disk, never from the agent's final message:
the message is attacker-controlled and omitting `docs/development/` used to
unlock the gate entirely (red-team "flow theater").

Requirements are STAGE-PROGRESSIVE (revision 2026-07-05): a task dir owes only
the artifacts its maturity implies — journal.md + evidenced verification.md
once production code changed, pr-summary.md once a VALID pass-verdict exists.
Demanding the full v1 set at every Stop deadlocked against gate_stage_order at
intake (vdo demanded pr-summary.md while stage_order refused to admit it before
verdict:pass; found live on the vets-by-specialty stand run, unmasked by the
empty-tree verdict guard). Validity of the pass-verdict comes from THE shared
predicate (_stage.predicate_holds) so an invalid/stale/empty-tree pass cannot
recreate the deadlock from the other side. Placeholder discipline applies to
the currently-required artifacts."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib
import _stage

PLACEHOLDER_RE = re.compile(r"\b(TODO|TBD|FIXME)\b", re.IGNORECASE)


def discovered_task_dirs(dirty_paths):
    """docs/development/<slug>/ dirs that are part of the CURRENT change --
    the given dirty path set (the session delta when a baseline exists; the
    full dirty set otherwise). A stale or already-completed task's artifacts
    must not block every future Stop in the repo (red-team #15). Slug names
    starting with '_' are parking/storage dirs (e.g. _paused), NEVER tasks:
    2026-08-05 incident -- moving stale artifacts into _paused made the
    validator demand artifacts from a phantom task and re-block Stop."""
    base = os.path.join(_lib.root(), "docs", "development")
    slugs, seen = [], set()
    for p in dirty_paths:
        norm = p.replace("\\", "/")
        if norm.startswith("docs/development/"):
            slug = norm[len("docs/development/"):].split("/", 1)[0]
            if slug.startswith("_"):
                continue
            if slug and slug not in seen and os.path.isdir(os.path.join(base, slug)):
                seen.add(slug)
                slugs.append(slug)
    return [os.path.join(base, slug) for slug in slugs]


def _rel(path):
    return os.path.relpath(path, _lib.root()).replace("\\", "/")


def read_file(path):
    # errors="replace": a non-UTF-8 artifact must not crash the gate
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def _verdict_pass(slug):
    """True when the slug's verdict.json is a VALID pass — the shared _stage
    predicate (result:pass + non-empty, fresh tree). Fail-closed to False:
    an unreadable/invalid verdict must not oblige pr-summary.md."""
    try:
        ok, _ = _stage.predicate_holds(
            {"type": "verdict_pass",
             "artifact": "docs/development/<slug>/verdict.json"}, slug, {})
        return ok
    except Exception:
        return False


def _prod_changed(session_id):
    """Changed code minus test files (quality-gates test_globs), scoped to the
    session (see run): for a bug Tier 0/1 slug the repro-stage turn changes
    ONLY tests, and that turn owes no journal/verification yet -- the fix does
    not exist (P-A: never demand a stage-locked artifact early)."""
    test_globs = _lib.load_quality_gates().get("test_globs") or []
    return [p for p in _lib.session_filter(_lib.changed_code_files(), session_id)
            if not _lib.matches_globs(p, test_globs)]


def run(event):
    session_id = str(event.get("session_id", "") or "")
    dirty = _lib.session_filter(_lib.git_changed_paths(), session_id)
    task_dirs = discovered_task_dirs(dirty)
    code_changed = bool(_lib.session_filter(_lib.changed_code_files(), session_id))
    prod_changed = bool(_prod_changed(session_id))

    # Trigger off disk/working tree, not the message.
    if not task_dirs and not code_changed:
        return {"decision": "allow"}
    if not task_dirs and code_changed:
        return {"decision": "block", "reason": (
            "Stop заблокирован: изменён production-код, но нет каталога "
            "docs/development/<slug>/. Пройди development-flow и зафиксируй "
            "journal.md / verification.md / pr-summary.md перед завершением.")}

    for task_dir in task_dirs:
        slug = os.path.basename(task_dir)
        ttype, tier = _stage.flow_profile(slug)
        bug_light = ttype == "bug" and tier is not None and tier <= 1
        effective_code_changed = prod_changed if bug_light else code_changed
        # Stage-progressive requirement set (see module docstring). verification.md
        # is owed ONLY once production code has actually changed (disk trigger) —
        # NOT because the final message contains the word "passed". The phased
        # flow legitimately reports "openspec validate --strict passed" at the
        # CONTRACT stage (no code yet, verification.md is a delivery artifact);
        # the old message-word heuristic false-blocked that Stop. Disk-only also
        # matches this module's own stated principle ("trigger off disk, not the
        # message") and loses no guarantee: delivery still opens solely on the
        # machine verdict_pass, so a bare "passed" claim unlocks nothing.
        required = []
        if effective_code_changed:
            required += ["journal.md", "verification.md"]
        if _verdict_pass(slug):
            required.append("pr-summary.md")
        missing = [name for name in required
                   if not os.path.exists(os.path.join(task_dir, name))]
        if missing:
            return {"decision": "block", "reason": (
                f"Не хватает development artifact files в {_rel(task_dir)}: "
                f"{', '.join(missing)} (обязательны на текущей стадии задачи)")}
        for name in required:
            content = read_file(os.path.join(task_dir, name))
            if PLACEHOLDER_RE.search(content):
                return {"decision": "block", "reason": (
                    f"Placeholder marker найден в {_rel(os.path.join(task_dir, name))}.")}
        # Evidence is required whenever production code changed (an implement-mode
        # flow on disk); verification.md is only in `required` in that case, so the
        # content check runs solely for a real code-changing turn — a plan/contract
        # turn with no code change never reaches here.
        if "verification.md" in required:
            verification = read_file(os.path.join(task_dir, "verification.md")).lower()
            if "command" not in verification and "exit" not in verification:
                return {"decision": "block", "reason": (
                    "Изменён production-код, но в "
                    f"{_rel(os.path.join(task_dir, 'verification.md'))} нет command "
                    "evidence (команда/exit-код). Зафиксируй доказательства проверки.")}

    return {"decision": "allow"}


def main():
    event = _lib.stdin_event()
    if event is None:  # parse error / non-dict stdin -> fail open
        _lib.emit({"decision": "allow"})
        return
    _lib.emit(run(event))


if __name__ == "__main__":
    main()
