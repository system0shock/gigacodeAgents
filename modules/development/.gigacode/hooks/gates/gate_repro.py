#!/usr/bin/env python3
"""gate_repro (Stop): the MECHANICAL producer of docs/development/<slug>/repro.json.

Spec 2026-07-05 §3.3 (red-evidence). For each active bug Tier 0/1 slug with an
agent-declared repro-request.json it runs the declared regression test via
quality-gates test.single_command and records the outcome: non-zero exit -> a
RED fact binding the declared test files' sha256 (this is what the red_fact
predicate and the Stop invariant consume); exit 0 -> "not-red" (the test does
not encode the bug — implement stays locked and the record names why).
repro.json is machine-owned (P6, gate_stage_order blocks agent writes), so red
cannot be self-reported (P4). Producer only: always returns allow — blocking
is the red_fact predicate's job. With an approved exception code (spec §3.6)
or a still-valid red-fact for the same declaration it is a no-op.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib
import _stage

REPRO_TIMEOUT_CEILING = 620  # below the 630s Stop hook timeout (as gate_verdict)


def _active_bug_slugs(session_id=""):
    """Seam for tests: active slugs narrowed to bug Tier 0/1 — session-scoped
    (a stale bug's repro-request must not be re-run for an unrelated session;
    machine fact writes would re-activate the stale slug)."""
    out = []
    for slug in sorted(_stage.session_active_slugs(session_id)):
        ttype, tier = _stage.flow_profile(slug)
        if ttype == "bug" and tier is not None and tier <= 1:
            out.append(slug)
    return out


def _intake_modules(slug):
    path = os.path.join(_lib.root(), "docs", "development", slug, "intake.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    mods = data.get("modules")
    return [m for m in mods if isinstance(m, str) and m.strip()] if mods else []


def _resolve_module(slug, data):
    explicit = data.get("module")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    intake = _intake_modules(slug)
    return intake[0] if len(intake) == 1 else None


def _load_request(slug):
    """Returns (data, exists). data is a dict or None; exists=False means the
    file is genuinely absent (clean no-op - a repro turn in progress must
    never be flagged). exists=True + a "__parse_error__" key in data means
    present-but-unreadable/wrong-shape (invalid JSON, or JSON whose root is
    not an object); _validate turns that into a precise error note."""
    path = os.path.join(_lib.root(), "docs", "development", slug,
                        "repro-request.json")
    if not os.path.exists(path):
        return None, False
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        return {"__parse_error__": str(exc)}, True
    if not isinstance(data, dict):
        return {"__parse_error__": "root value is not a JSON object"}, True
    return data, True


def _validate(slug, data):
    """Returns (req, error_note); exactly one is non-None. data is always a
    dict here (see _load_request)."""
    if "__parse_error__" in data:
        return None, ("repro-request.json is not valid JSON: %s"
                      % data["__parse_error__"])
    test_id = data.get("test_id")
    files = data.get("test_files")
    if not (isinstance(test_id, str) and test_id.strip()):
        return None, "repro-request.json: test_id missing or empty"
    if not (isinstance(files, list) and files
            and all(isinstance(f, str) and f.strip() for f in files)):
        return None, "repro-request.json: test_files must be a non-empty list of paths"
    module = _resolve_module(slug, data)
    intake = _intake_modules(slug)
    test_cfg = _lib.test_config()
    test_globs = _lib.load_quality_gates().get("test_globs") or []
    normalized_files = [f.strip().replace("\\", "/") for f in files]
    if (isinstance(test_globs, list) and test_globs
            and not all(_lib.matches_globs(path, test_globs)
                        for path in normalized_files)):
        return None, ("repro-request.json: every test_files path must match "
                      "quality-gates.json test_globs")
    if module is None and len(intake) > 1 and _lib.reactor_modules(test_cfg):
        return None, ("repro-request.json: intake.modules has %d entries (%s); "
                      "declare which one in the \"module\" field"
                      % (len(intake), ", ".join(intake)))
    if module and _lib.reactor_modules(test_cfg) and not _lib.module_by_name(
            test_cfg, module):
        return None, ("repro-request.json: module \"%s\" is not in "
                      "quality-gates.json reactor.modules" % module)
    return ({"test_id": test_id.strip(),
             "test_files": normalized_files,
             "module": module}, None)


def _declared(slug):
    """Back-compat shim over _load_request + _validate: returns the resolved
    request dict, or None when absent OR invalid. run() uses _load_request +
    _validate directly so it can tell those two cases apart and write a
    structured error fact for the invalid one; other callers (and existing
    tests) that only need the resolved request keep this simpler surface."""
    data, exists = _load_request(slug)
    if not exists:
        return None
    req, _error_note = _validate(slug, data)
    return req


def _fact_path(slug):
    return os.path.join(_lib.root(), "docs", "development", slug, "repro.json")


def _fact_fresh(slug, req):
    """A valid red-fact for the SAME declaration -> skip the re-run (idempotent
    Stop). Any mismatch (test edited, different test_id) means re-produce."""
    try:
        with open(_fact_path(slug), "r", encoding="utf-8") as handle:
            fact = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return False
    if fact.get("result") != "red" or fact.get("test_id") != req["test_id"]:
        return False
    if "module" in fact and fact.get("module") != req.get("module"):
        return False
    tree = fact.get("tree")
    if not isinstance(tree, dict) or set(tree) != set(req["test_files"]):
        return False
    for rel, digest in tree.items():
        # I1: an "absent" digest is never fresh -- force re-produce (which,
        # if the file is still genuinely absent, writes an "error" fact
        # instead of idempotently reusing a stale ghost red-fact forever).
        if digest == "absent":
            return False
        current = _lib.file_sha256(
            os.path.join(_lib.root(), *rel.split("/"))) or "absent"
        if current != digest:
            return False
    return True


def _write_fact(slug, fact):
    out = _fact_path(slug)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(fact, handle, ensure_ascii=False, indent=2)


def produce_for(slug, req, cmd_template, timeout):
    tree = {rel: (_lib.file_sha256(os.path.join(_lib.root(), *rel.split("/")))
                  or "absent")
            for rel in req["test_files"]}
    # I1 (final-review fix): a declared test_files entry that does not exist
    # on disk can never encode the bug. Left unchecked, an "absent" digest in
    # the tree matched "absent" == "absent" forever (the red_fact predicate's
    # stale check), so a nonexistent declared file combined with a nonzero
    # exit from the (probably unrelated) command minted a permanent ghost
    # red-fact. Catch it BEFORE running anything: no command execution, an
    # explicit "error" result naming the missing file(s), distinct exit_code
    # (-3, distinguishing from -1 "could not run" and -2 "timed out").
    missing = [rel for rel, digest in tree.items() if digest == "absent"]
    if missing:
        fact = {"result": "error", "test_id": req["test_id"], "exit_code": -3,
                "module": req.get("module"), "tree": tree, "note": (
                    "declared test_files missing on disk: %s" % ", ".join(missing))}
        _write_fact(slug, fact)
        return fact
    test_cfg = _lib.test_config()
    module_cfg = (_lib.module_by_name(test_cfg, req["module"])
                  if req.get("module") else None)
    coordinate = module_cfg["coordinate"] if module_cfg else ""
    cwd = module_cfg.get("path") if module_cfg and module_cfg.get("path") else None
    env = _lib.build_test_env(test_cfg, module_cfg)
    cmd = cmd_template.replace("{module}", coordinate).replace(
        "{test_id}", req["test_id"])
    rc, tail = _lib.run_command(cmd, timeout, cwd=cwd, env=env)
    if rc == 0:
        result = "not-red"
        note = ("declared test PASSED on the current tree - it does not encode "
                "the bug. Assert the WRONG behavior; confirm module/env; the bug "
                "is what intake.actual describes. Then re-run.")
    elif rc == -1:
        result, note = "error", "single test command could not run: %s" % tail
    elif rc == -2:
        result, note = "error", "single test command timed out after %ss" % timeout
    elif rc > 0:
        result, note = "red", "exit %s" % rc
    else:
        # signal-killed / abnormal termination is NOT evidence the test
        # encodes the bug - a false red-fact here would unlock implement
        result, note = "error", "abnormal termination (rc %s): %s" % (rc, tail)
    fact = {"result": result, "test_id": req["test_id"], "exit_code": rc,
            "module": req.get("module"), "tree": tree, "note": note}
    _write_fact(slug, fact)
    return fact


def run(event):
    if event.get("hook_event_name") != "Stop":
        return {"decision": "allow"}
    session_id = str(event.get("session_id", "") or "")
    qg = _lib.load_quality_gates()
    test_cfg = qg.get("test") if isinstance(qg.get("test"), dict) else {}
    cmd_template = (test_cfg.get("single_command") or "").strip()
    timeout = test_cfg.get("timeout_seconds", 600)
    timeout = max(1, timeout) if isinstance(timeout, (int, float)) else 600
    timeout = min(int(timeout), REPRO_TIMEOUT_CEILING)
    for slug in _active_bug_slugs(session_id):
        if _stage._bug_exception(slug):
            continue  # human-approved substitute: nothing to produce
        data, exists = _load_request(slug)
        if not exists:
            continue  # no declaration yet -> nothing to run (clean repro turn)
        req, error_note = _validate(slug, data)
        if error_note:
            _write_fact(slug, {
                "result": "error",
                "test_id": data.get("test_id") if isinstance(data.get("test_id"), str) else None,
                "exit_code": -4, "tree": {}, "note": error_note})
            continue  # present but invalid -> loud, not a silent no-op
        if _fact_fresh(slug, req):
            continue
        if not cmd_template:
            _write_fact(slug, {
                "result": "error", "test_id": req["test_id"], "exit_code": -1,
                "tree": {}, "note": (
                    "test.single_command is not configured in "
                    ".gigacode/quality-gates.json; a targeted test run is "
                    "required to record the red-fact - implement stays locked "
                    "until a human sets it")})
            continue
        produce_for(slug, req, cmd_template, timeout)
    return {"decision": "allow"}


def main():
    event = _lib.stdin_event()
    if event is None:
        _lib.emit({"decision": "allow"})
        return
    _lib.emit(run(event))


if __name__ == "__main__":
    main()
