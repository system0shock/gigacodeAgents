#!/usr/bin/env python3
"""gate_verdict (Stop): the MECHANICAL producer of docs/development/<slug>/verdict.json.

WI-11/ADR-3. verdict.json gates the delivery stage (gate_stage_order's
`verdict_pass` predicate reads result == "pass"), so its result must NOT be the
agent's self-report (P4): it is set from the REAL exit code of the configured
test command. The agent cannot write verdict.json itself — it is machine-owned
(gate_stage_order blocks agent file-tool writes to it, P6) and produced here, in
the router process, so there is no tool call for the agent to fake.

Runs at Stop, like gate_build: for each task dir with an uncommitted change and an
existing openspec change (tasks.md = we are at/after verify), it runs the test
command and writes the verdict. Returns allow — it produces, it does not block;
the delivery verdict_pass predicate does the gating. With no active task (or no
openspec change yet) it is a silent no-op; with an active change but no
configured test command it writes an explicit fail verdict naming the missing
test.command.

risk fields are mechanical (from diff/journal/router-state). Some depend on
not-yet-built pieces and carry a documented v1 default: out_of_contract_files=
null (WI-7 contract.json). overshoot_asks (P2.4) reads router-state's
overshoot:<session> counter, which router.py increments on every
gate_scope_guard `ask` and saturates at 10 (load_state's anti-seeding window
admits only 0..10) — a risk SIGNAL, not an exact lifetime count, same as the
Stop-budget counter it sits next to.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib
import _stage

VERDICT_TIMEOUT_CEILING = 620  # outer Stop budget also covers gate_build before this


def _development_slug(path):
    """Return a task slug for a docs/development path. Directories beginning
    with '_' are reserved storage and must never receive machine verdicts."""
    norm = path.replace("\\", "/")
    prefix = "docs/development/"
    if not norm.startswith(prefix):
        return ""
    slug = norm[len(prefix):].split("/", 1)[0]
    return "" if slug.startswith("_") else slug


def _active_slugs(session_id=""):
    """Task slugs with an uncommitted change under docs/development/<slug>/ —
    session-scoped (dirty-tree deadlock fix): pre-existing dirt is foreign,
    and machine verdict writes must not re-activate stale slugs."""
    slugs, seen = [], set()
    base = os.path.join(_lib.root(), "docs", "development")
    for p in _lib.session_filter(_lib.git_changed_paths(), session_id):
        slug = _development_slug(p)
        if slug and slug not in seen and os.path.isdir(os.path.join(base, slug)):
            seen.add(slug)
            slugs.append(slug)
    return slugs


def _infer_modules(paths):
    """Distinct top-level modules touched: src/<m>/.. or modules/<m>/.. ."""
    mods = set()
    for p in paths:
        parts = p.replace("\\", "/").split("/")
        if len(parts) >= 2 and parts[0] in ("src", "modules"):
            mods.add(parts[1])
    return mods


def _open_questions(slug):
    """Unresolved intake inputs (mechanical): length of intake.json missing_inputs.
    Empty required fields are already enforced before contract (intake_complete),
    so by verify the remaining signal is the explicitly-listed open inputs."""
    path = os.path.join(_lib.root(), "docs", "development", slug, "intake.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return 0
    missing = data.get("missing_inputs")
    return len(missing) if isinstance(missing, list) else 0


def _read_state():
    path = os.path.join(_lib.root(), ".gigacode", "logs", "router-state.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(state, dict):
        return {}
    # Same anti-seeding window as router.load_state (distrust agent-writable
    # counters): keep only small non-negative ints.
    return {k: v for k, v in state.items() if isinstance(v, int) and 0 <= v <= 10}


def _budget_left(event):
    """Remaining Stop budget for this session (from router-state.json). The
    budget itself comes from router.config.json's stop_block_budget (P2.4) —
    a mismatched hardcoded default here used to silently disagree with the
    router's actual budget."""
    state = _read_state()
    budget = _lib.load_router_config().get("stop_block_budget", 2)
    budget = budget if isinstance(budget, int) and budget > 0 else 2
    key = "stop:" + str(event.get("session_id", "default"))
    count = state.get(key, 0) if isinstance(state, dict) else 0
    count = count if isinstance(count, int) and count >= 0 else 0
    return max(0, budget - count)


def _overshoot_asks(event):
    """gate_scope_guard asks this session. Primary source: the router-state
    counter (P2.4, saturates at 10 — load_state's anti-seeding window). This
    is a risk SIGNAL, not an exact lifetime count: it caps at 10 the same way
    the Stop budget's own counters do. Fallback (state key absent — one-time
    migration): scan the journal filtered by session_id (WI-2 field); a
    multi-session feature undercounts — accepted, the signal is per-session
    like the stop budget."""
    state = _read_state()
    key = "overshoot:" + str(event.get("session_id", "default"))
    if isinstance(state.get(key), int):
        return state[key]
    sid = event.get("session_id")
    path = os.path.join(_lib.root(), ".gigacode", "logs", "decisions.jsonl")
    count = 0
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if (rec.get("kind") == "gate"
                        and rec.get("gate") == "gate_scope_guard"
                        and rec.get("decision") == "ask"
                        and (not sid or rec.get("session_id") == sid)):
                    count += 1
    except OSError:
        return 0
    return count


def _out_of_contract(slug, changed):
    """Count changed code files outside the contract's scope_globs (WI-8). None
    when no usable contract exists for the slug (the field stays null)."""
    path = os.path.join(_lib.root(), "docs", "development", slug, "contract.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
    globs = data.get("scope_globs")
    if not isinstance(globs, list) or not globs:
        return None
    return sum(1 for p in changed if not _lib.matches_globs(p, globs))


def compute_risk(slug, event):
    session_id = str((event or {}).get("session_id", "") or "")
    changed = _lib.session_filter(_lib.changed_code_files(), session_id)
    return {
        "scope_diff_files": len(changed),
        "modules_touched": len(_infer_modules(changed)),
        "open_questions": _open_questions(slug),
        "iteration_budget_left": _budget_left(event),
        "out_of_contract_files": _out_of_contract(slug, changed),  # WI-8 (null w/o contract)
        "overshoot_asks": _overshoot_asks(event),  # P2.4: router-state counter (journal fallback)
    }


def _flow(slug):
    ttype, tier = _stage.flow_profile(slug)
    exc = _stage._bug_exception(slug) if ttype == "bug" else ""
    return {"task_type": ttype or None, "tier": tier, "exception": exc or None}


def _verify_ready(slug):
    """A verdict is produced at/after verify: for the feature flow (and bug
    Tier 2) that is the openspec change (tasks.md, as before); a bug Tier 0/1
    slug is ALWAYS verify-ready — run() already requires changed code before
    producing, and a fail verdict naming the real blocker (red suite at repro
    stage, missing red-fact after a premature fix) beats a silently absent
    verdict (spec §3.4; same philosophy as the explicit no-test-command fail)."""
    if os.path.isfile(os.path.join(_lib.root(), "openspec", "changes", slug,
                                   "tasks.md")):
        return True
    ttype, tier = _stage.flow_profile(slug)
    return ttype == "bug" and tier is not None and tier <= 1


def _write_verdict(slug, verdict):
    out = os.path.join(_lib.root(), "docs", "development", slug, "verdict.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(verdict, handle, ensure_ascii=False, indent=2)


def produce_for(slug, selection, timeout, event, changed):
    """Run the selected (reactor or full) test command and write the verdict
    for one slug. Returns the verdict. `changed` is the session's changed code
    list — the verdict binds ONLY it (code_tree(changed)), so foreign dirt
    cannot stale the verdict."""
    rc, tail = _lib.run_command(selection["command"], timeout,
                                cwd=selection["cwd"], env=selection["env"])
    if rc == 0:
        result, findings = "pass", []
    elif rc == -1:
        result, findings = "fail", ["test command could not run: %s" % tail]
    elif rc == -2:
        result, findings = "fail", ["test command timed out after %ss" % timeout]
    else:
        result, findings = "fail", ["test command failed (exit %s):\n%s" % (rc, tail)]
    flow = _flow(slug)
    if (result == "pass" and flow["task_type"] == "bug"
            and flow["tier"] is not None and flow["tier"] <= 1
            and not flow["exception"]):
        # A broken stages.json must not escape produce_for: the Stop route is
        # not safety_critical, so an exception here would fail OPEN (allow)
        # and silently skip verdict production for every remaining slug. Fail
        # closed per slug instead: an unresolvable red-fact check is a fail
        # verdict naming the config problem (same pattern as no-test-command).
        try:
            doc = _stage.load_doc()
            ok, label = _stage.predicate_holds(
                {"type": "red_fact",
                 "artifact": "docs/development/<slug>/repro.json"},
                slug, _stage.cfg_from_doc(doc))
        except (OSError, ValueError) as exc:  # JSONDecodeError is a ValueError
            ok, label = False, "red_fact:config-error (%s)" % exc
        if not ok:
            result = "fail"
            findings = findings + [
                "red-fact невалиден (%s): для bug-задачи вердикт pass требует "
                "целый red-факт — заявленный регрессионный тест должен "
                "существовать в тех же байтах, что падал до фикса" % label]
    verdict = {"stage": "verify", "result": result, "tree": _lib.code_tree(changed),
               "flow": flow,
               "test_selection": {"mode": selection["mode"],
                                  "coordinates": selection["coordinates"]},
               "risk": compute_risk(slug, event), "findings": findings}
    _write_verdict(slug, verdict)
    return verdict


def run(event):
    if event.get("hook_event_name") != "Stop":
        return {"decision": "allow"}
    session_id = str(event.get("session_id", "") or "")
    test_cfg = _lib.test_config()
    changed = _lib.session_filter(_lib.changed_code_files(), session_id)
    selection = _lib.resolve_test_selection(changed)
    if selection["mode"] == "none" or not selection["command"]:
        # No mechanical pass signal is possible. Leave an explicit fail verdict
        # (only once a change exists) so the delivery stop names the real
        # blocker instead of silently never opening.
        for slug in _active_slugs(session_id):
            if _verify_ready(slug):
                _write_verdict(slug, {
                    "stage": "verify", "result": "fail",
                    "flow": _flow(slug),
                    "risk": compute_risk(slug, event),
                    "findings": ["test.command is not configured (nor a reactor) in "
                                 ".gigacode/quality-gates.json; a real test "
                                 "command is required for a passing verdict - "
                                 "delivery stays closed until a human sets it"]})
        return {"decision": "allow"}
    timeout = test_cfg.get("timeout_seconds", 600)
    timeout = max(1, timeout) if isinstance(timeout, (int, float)) else 600
    timeout = min(int(timeout), VERDICT_TIMEOUT_CEILING)
    # A verdict binds the production-code state it tested. With no changed code,
    # running tests against the unchanged tree and recording pass would self-grant
    # delivery on a plan-only Stop (found live 2026-07-04: telegram-owner-field got
    # result:pass with empty tree before any implement work). Skip production; a
    # stale verdict from a prior run is left in place (the empty-tree predicate
    # invalidates it), and a fail verdict for an unimplemented task is noise.
    if not changed:
        return {"decision": "allow"}
    for slug in _active_slugs(session_id):
        # produce a verdict only once verify-ready (openspec tasks.md, or a bug
        # Tier 0/1 slug which has no openspec change but is still verify-ready)
        if _verify_ready(slug):
            produce_for(slug, selection, timeout, event, changed)
    return {"decision": "allow"}


def main():
    event = _lib.stdin_event()
    if event is None:
        _lib.emit({"decision": "allow"})
        return
    _lib.emit(run(event))


if __name__ == "__main__":
    main()
